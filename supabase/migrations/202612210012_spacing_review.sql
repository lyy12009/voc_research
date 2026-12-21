begin;
-- Add cross-day cloze streaks and observed gaps; preserve the existing RPC contract.
create or replace function vocab_teacher.local_teacher_review(token_arg text, op text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  cred vocab_teacher.local_teacher_credentials%rowtype;
  requested_class text := nullif(packet->>'class_name','');
  requested_course text := nullif(packet->>'course_id','');
  from_day date;
  to_day date;
  result jsonb;
begin
  if coalesce(token_arg,'') !~ '^[0-9a-f]{64}$' then raise exception 'teacher_denied'; end if;
  select a.* into cred from vocab_teacher.local_teacher_credentials a
    join vocab_teacher.local_teacher_sessions s on s.username=a.username
    join vocab_teacher.account_operators o on (o.issuer,o.subject)=(a.owner_issuer,a.owner_subject)
    join vocab_teacher.identities i on (i.issuer,i.subject)=(o.issuer,o.subject)
  where s.token_hash=extensions.digest(token_arg,'sha256') and s.expires_at>now()
    and a.enabled and not a.needs_activation and i.active for share of a,i;
  if not found then raise exception 'teacher_denied'; end if;
  if requested_class is null or not exists(select 1 from vocab_teacher.local_teacher_class_grants g
    where (g.username,g.class_name)=(cred.username,requested_class)) then
    raise exception 'teacher_denied'; end if;
  from_day := (packet->>'date_from')::date;
  to_day := (packet->>'date_to')::date;
  if from_day is null or to_day is null or to_day<from_day or to_day-from_day>30 then
    raise exception 'invalid_teacher_date'; end if;
  if op not in ('courses','summary') then raise exception 'teacher_denied'; end if;
  if op='summary' and coalesce(requested_course,'') !~ '^[A-Za-z0-9_.-]{1,90}$' then
    raise exception 'invalid_course'; end if;
  if op='courses' then
    select coalesce(jsonb_agg(to_jsonb(q) order by q.last_day desc,q.course_id),'[]'::jsonb) into result from (
      select d.course_id,max(d.practice_date) as last_day
      from vocab_private.daily d
      join vocab_teacher.student_classes sc on sc.student_code=d.student_code
      join vocab_teacher.resources r on (r.kind,r.name,r.issuer,r.subject)=('student',d.student_code,cred.owner_issuer,cred.owner_subject)
      where sc.class_name=requested_class and d.practice_date between from_day and to_day
      group by d.course_id order by last_day desc,d.course_id limit 500
    ) q;
  else
    -- Same student scope as existing practice records. Class roster is not sent to the browser.
    with roster as (
      select sc.student_code from vocab_teacher.student_classes sc
      join vocab_teacher.resources r on (r.kind,r.name,r.issuer,r.subject)=('student',sc.student_code,cred.owner_issuer,cred.owner_subject)
      where sc.class_name=requested_class
    ), scoped as (
      select d.student_code,d.session_id,d.practice_date,d.course_id,d.course_version
      from vocab_private.daily d join roster r on r.student_code=d.student_code
      where d.practice_date between from_day and to_day and d.course_id=requested_course
    ), observed_words as (
      select s.student_code,s.session_id,s.practice_date,w.item->>'id' as word_id,w.item->>'word' as word
      from scoped s join vocab_private.courses c on (c.id,c.version)=(s.course_id,s.course_version)
      cross join lateral jsonb_array_elements(c.document->'words') w(item)
    ), catalog as (
      select w.word_id,max(w.word) as word,count(distinct w.student_code) as assigned_students
      from observed_words w group by w.word_id
    ), answers as (
      select w.word_id,w.student_code,w.practice_date,e.session_id,e.event_id,e.received_at,
        e.payload->>'questionType' as question_type,e.correct_server,
        e.payload->>'firstAttempt'='true' as is_first,
        case when e.payload->>'sequence' ~ '^[0-9]{1,12}$' then (e.payload->>'sequence')::bigint end as seq
      from observed_words w join vocab_private.events e on e.session_id=w.session_id and e.payload->>'wordId'=w.word_id
      where e.payload->>'action'='answer' and e.correct_server is not null
        and e.payload->>'questionType' in ('audio_match','meaning_match','context_cloze')
    ), latest_first as (
      -- One explicitly marked first-answer per student/word/stage, latest practice day.
      -- Do not infer a first answer when older payloads lacked the firstAttempt marker.
      select distinct on (a.word_id,a.student_code,a.question_type)
        a.word_id,a.student_code,a.question_type,a.correct_server
      from answers a where a.is_first
      order by a.word_id,a.student_code,a.question_type,a.practice_date desc,a.seq asc nulls last,a.received_at,a.event_id
    ), day_first as (
      -- Keep every started session whose registered version contains this word,
      -- even if cloze is unfinished. Missing/ambiguous first answers break a streak.
      select w.word_id,w.student_code,w.practice_date,
        case when count(a.event_id) filter(where a.is_first)=1
          then bool_and(a.correct_server) filter(where a.is_first) end as first_correct,
        count(a.event_id)>0 as had_cloze
      from observed_words w left join answers a on
        (a.word_id,a.student_code,a.session_id)=(w.word_id,w.student_code,w.session_id)
        and a.question_type='context_cloze'
      group by w.word_id,w.student_code,w.practice_date
    ), recent as (
      select d.*,row_number() over(partition by word_id,student_code order by practice_date desc) as rn
      from day_first d
    ), person as (
      select word_id,student_code,
        count(*) filter(where rn<=2 and first_correct is not null)=2 as paired,
        count(*) filter(where rn<=2 and first_correct is true)=2 as both_correct,
        coalesce(min(rn) filter(where first_correct is distinct from true)-1,count(*)) as streak
      from recent group by word_id,student_code
    ), streaks as (
      select word_id,count(*) filter(where paired) as paired_n,
        count(*) filter(where both_correct) as paired_correct,
        count(*) filter(where streak>=3) as streak3_n
      from person group by word_id
    ), observed_gaps as (
      select word_id,student_code,practice_date,
        practice_date-lag(practice_date) over(partition by word_id,student_code order by practice_date) as gap
      from day_first where had_cloze
    ), gaps as (
      select word_id,count(gap) as gap_n,round(avg(gap),2) as mean_gap_days
      from observed_gaps group by word_id
    ), day_scores as (
      select word_id,practice_date,count(*) as started_n,
        count(*) filter(where first_correct is not null) as first_n,
        count(*) filter(where first_correct is true) as first_correct
      from day_first group by word_id,practice_date
    ), trends as (
      select word_id,jsonb_agg(jsonb_build_object('day',practice_date,'started_n',started_n,
        'first_n',first_n,'first_correct',first_correct) order by practice_date) as trend
      from day_scores group by word_id
    ), total as (
      select a.word_id,count(distinct a.student_code) as respondents,count(*) as attempts,
        count(*) filter(where not a.correct_server) as errors,max(a.practice_date) as latest_day
      from answers a group by a.word_id
    ), firsts as (
      select l.word_id,
        count(*) filter(where l.question_type='audio_match') as audio_n,
        count(*) filter(where l.question_type='audio_match' and l.correct_server) as audio_correct,
        count(*) filter(where l.question_type='meaning_match') as meaning_n,
        count(*) filter(where l.question_type='meaning_match' and l.correct_server) as meaning_correct,
        count(*) filter(where l.question_type='context_cloze') as cloze_n,
        count(*) filter(where l.question_type='context_cloze' and l.correct_server) as cloze_correct
      from latest_first l group by l.word_id
    ), rows as (
      select c.word_id,c.word,c.assigned_students,coalesce(t.respondents,0) as respondents,
        coalesce(t.attempts,0) as attempts,coalesce(t.errors,0) as errors,t.latest_day,
        coalesce(f.audio_n,0) as audio_n,coalesce(f.audio_correct,0) as audio_correct,
        coalesce(f.meaning_n,0) as meaning_n,coalesce(f.meaning_correct,0) as meaning_correct,
        coalesce(f.cloze_n,0) as cloze_n,coalesce(f.cloze_correct,0) as cloze_correct,
        coalesce(st.paired_n,0) as paired_n,coalesce(st.paired_correct,0) as paired_correct,
        coalesce(st.streak3_n,0) as streak3_n,coalesce(g.gap_n,0) as gap_n,g.mean_gap_days,
        coalesce(tr.trend,'[]'::jsonb) as trend
      from catalog c left join total t using(word_id) left join firsts f using(word_id)
      left join streaks st using(word_id) left join gaps g using(word_id) left join trends tr using(word_id)
      order by (f.cloze_correct::numeric/nullif(f.cloze_n,0)) asc nulls first,
        coalesce(t.errors,0) desc,c.word,c.word_id limit 501
    )
    select jsonb_build_object('class_name',requested_class,'course_id',requested_course,
      'class_size',(select count(*) from roster),
      'session_count',(select count(*) from scoped),
      'truncated',(select count(*)>500 from rows),
      'words',coalesce((select jsonb_agg(to_jsonb(q)) from (select * from rows limit 500) q),'[]'::jsonb))
    into result;
  end if;
  insert into vocab_teacher.audit(issuer,subject,action,resource)
    values('urn:vocabresearch:local-teacher',cred.username,'local_review_'||op,coalesce(requested_course,''));
  return result;
end
$$;
revoke all on function vocab_teacher.local_teacher_review(text,text,jsonb) from public,anon,authenticated;
grant execute on function vocab_teacher.local_teacher_review(text,text,jsonb) to vocab_teacher_runtime;
commit;
