begin;
-- Additive schedule metadata, preserving every existing assignment/answer.
alter table vocab_private.delayed_tests add column regular_test_date date
  check (regular_test_date is null or (extract(isodow from end_date)=5
         and regular_test_date between end_date+17 and end_date+21));
-- Recompute the generated flag only; legacy values are unchanged.
alter table vocab_private.delayed_tests drop column is_makeup;
alter table vocab_private.delayed_tests add column is_makeup boolean generated always as
  (test_date > coalesce(regular_test_date,end_date+14)) stored;

-- Only one scheduled practice version per course/date. Teachers can update their draft
-- before the day's version is published; never silently change a research exposure.
create unique index vocab_course_one_pilot_day on vocab_private.courses
  (id,(document->>'practiceDate')) where document->>'scheduleRole' in ('intro','review');
create unique index vocab_course_one_pilot_delayed on vocab_private.courses
  (id) where document->>'scheduleRole'='delayed';

-- Keep the original event and grading API private; enforce the scheduled start date server-side.
alter function public.vocab_request(jsonb) set schema vocab_private;
alter function vocab_private.vocab_request(jsonb) rename to vocab_request_before_week4;
revoke all on function vocab_private.vocab_request_before_week4(jsonb) from public,anon,authenticated;
create function public.vocab_request(packet jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
  reply jsonb;
  doc jsonb;
  op text := packet->>'operation';
  today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
begin
  if op='daily_start' then
    reply := vocab_private.vocab_request_v1(packet || '{"operation":"daily_status"}');
    if reply->>'ok' is distinct from 'true' then return reply; end if;
    if reply->>'status'='not_started' then
      select document into doc from vocab_private.courses
        where id=packet->>'courseId' and version=packet->>'courseVersion' and active;
      if doc ? 'scheduleRole' then
        if doc->>'scheduleRole' not in ('intro','review')
           or doc->>'practiceDate' is distinct from today::text then
          return reply || '{"ok":false,"error":"practice_not_scheduled_today"}';
        end if;
      elsif exists(select from vocab_private.courses where id=packet->>'courseId' and document ? 'scheduleRole') then
        return reply || '{"ok":false,"error":"practice_not_scheduled_today"}';
      end if;
    end if;
  end if;
  return vocab_private.vocab_request_before_week4(packet);
end
$$;
revoke all on function public.vocab_request(jsonb) from public,anon,authenticated;
grant execute on function public.vocab_request(jsonb) to anon;

create or replace function public.vocab_delayed(packet jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
 op text := packet->>'operation';
 scoped jsonb;
 assessment vocab_private.delayed_tests%rowtype;
 words jsonb;
 answers jsonb := packet->'answers';
 today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
 status text;
begin
 scoped := vocab_private.vocab_request_v1(packet || '{"operation":"daily_status"}');
 if scoped->>'ok' is distinct from 'true' then return scoped; end if;
 scoped := jsonb_build_object('ok',true,'requestId',packet->>'requestId','protocol','supabase-v1','appVersion','0.3.11');
 if op is null or op not in ('delayed_status','delayed_submit') then return scoped || '{"ok":false,"error":"invalid_operation"}'; end if;
 select * into assessment from vocab_private.delayed_tests
   where student_code=packet->>'studentCode' and course_id=packet->>'courseId' for update;
 if not found then return scoped || '{"status":"not_assigned"}'; end if;
 status := case
   when assessment.submitted_at is not null then 'submitted'
   when today between coalesce(assessment.regular_test_date,assessment.end_date+8) and coalesce(assessment.regular_test_date,assessment.end_date+14) then 'open'
   when today=assessment.makeup_date then 'open_makeup'
   when today<coalesce(assessment.regular_test_date,assessment.end_date+8) then 'not_open'
   when today<assessment.makeup_date then 'makeup_scheduled'
   else 'missing' end;
 scoped := scoped || jsonb_build_object('status',status,'courseVersion',assessment.course_version,
   'opens',coalesce(assessment.regular_test_date,assessment.end_date+8),'closes',coalesce(assessment.regular_test_date,assessment.end_date+14),'makeupDate',assessment.makeup_date);
 if op='delayed_status' or status not in ('open','open_makeup') then return scoped; end if;
 if assessment.course_version is distinct from packet->>'courseVersion' then
   return scoped || '{"ok":false,"error":"version_mismatch"}';
 end if;
 select document->'words' into words from vocab_private.courses
   where id=assessment.course_id and version=assessment.course_version;
 if jsonb_typeof(answers) is distinct from 'object' then return scoped || '{"ok":false,"error":"invalid_answers"}'; end if;
 if (select count(*) from jsonb_object_keys(answers)) <> jsonb_array_length(words)
   or exists (select from jsonb_array_elements(words) w
     where jsonb_typeof(answers->(w->>'id')) is distinct from 'string'
       or char_length(answers->>(w->>'id')) > 1000) then
   return scoped || '{"ok":false,"error":"invalid_answers"}';
 end if;
 insert into vocab_private.delayed_answers
 select assessment.student_code,assessment.course_id,w->>'id',a.raw,w->>'word',coalesce(w->>'category','unknown'),
   case when b.hit then 'target' when b.alt then 'accepted_alternative'
     when b.normalized='' then 'blank' else 'incorrect' end,b.hit,b.hit or b.alt
 from jsonb_array_elements(words) w
 cross join lateral (select answers->>(w->>'id') raw) a
 cross join lateral (
   select n.value normalized, n.value=vocab_private.norm(w->>'word') hit,
     n.value<>'' and exists(select from jsonb_array_elements_text(coalesce(w->'accepted','[]')) x
       where n.value=vocab_private.norm(x)) alt
   from (select vocab_private.norm(a.raw) value) n
 ) b;
 update vocab_private.delayed_tests set test_date=today,submitted_at=statement_timestamp()
   where student_code=assessment.student_code and course_id=assessment.course_id;
 return scoped || '{"status":"submitted"}';
end
$$;
revoke all on function public.vocab_delayed(jsonb) from public,anon,authenticated;
grant execute on function public.vocab_delayed(jsonb) to anon;

create or replace function vocab_teacher.delayed(iss text, sub text, packet jsonb) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
 op text := packet->>'operation';
 code text := packet->>'student';
 course text := packet->>'course';
 ver text := packet->>'version';
 ended date := (packet->>'end_date')::date;
 makeup date := (packet->>'makeup_date')::date;
 today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
 assessment vocab_private.delayed_tests%rowtype;
 scheduled date := (packet->>'regular_test_date')::date;
 assigned_code text;
 assigned_doc jsonb;
begin
 if not exists (select from vocab_teacher.identities i where (i.issuer,i.subject)=(iss,sub) and active) then
   raise exception 'teacher_denied';
 end if;
 if op='history' then
   return (with records as materialized (
     select d.student_code,d.course_id,d.course_version,d.practice_date,d.session_id,
       e.event_id,e.received_at,e.correct_server,w.item->>'id' word_id,e.payload->>'stage' stage,
       e.payload->>'action' action,e.payload->>'questionType' question_type,
       e.payload->>'wordAttempt' word_attempt,e.payload->>'submissionId' submission_id,
       e.payload->>'selected' selected,e.payload->>'elapsedSessionMs' elapsed_session_ms,
       case when e.payload->>'questionType'='context_cloze'
         then vocab_private.norm(e.payload->>'selected')=vocab_private.norm(w.item->>'word') end target_hit
     from vocab_private.daily d
     join vocab_teacher.resources c on (c.kind,c.name,c.issuer,c.subject)=('course',d.course_id,iss,sub)
     join vocab_teacher.resources s on (s.kind,s.name,s.issuer,s.subject)=('student',d.student_code,iss,sub)
     join vocab_private.events e using (session_id)
     join vocab_private.courses v on (v.id,v.version)=(d.course_id,d.course_version)
     join lateral (select item from jsonb_array_elements(v.document->'words') item
       where item->>'id'=e.payload->>'wordId') w on true
     where (nullif(code,'') is null or d.student_code=code)
     limit 5001
   )
   select case when count(*)>5000 then '{"overflow":true}'::jsonb
     else jsonb_build_object('events',coalesce(jsonb_agg(to_jsonb(records)),'[]')) end from records);
 end if;

 if op='read' then
   return (with tests as materialized (
     select d.*,case when d.submitted_at is not null then 'submitted'
       when today between coalesce(d.regular_test_date,d.end_date+8) and coalesce(d.regular_test_date,d.end_date+14) then 'open'
       when today=d.makeup_date then 'open_makeup'
       when today<coalesce(d.regular_test_date,d.end_date+8) then 'not_open' when today<d.makeup_date then 'makeup_scheduled' else 'missing' end status,
       today>coalesce(d.regular_test_date,d.end_date+14) and (d.submitted_at is null or d.is_makeup) as missed_regular_window
     from vocab_private.delayed_tests d
     join vocab_teacher.resources c on (c.kind,c.name,c.issuer,c.subject)=('course',d.course_id,iss,sub)
     join vocab_teacher.resources s on (s.kind,s.name,s.issuer,s.subject)=('student',d.student_code,iss,sub)
     where (nullif(course,'') is null or d.course_id=course) and (nullif(code,'') is null or d.student_code=code)
     limit 5001
   ), answers as materialized (
     select a.*,t.test_date,t.delay_days,t.course_version,t.is_makeup,t.regular_test_date
     from tests t join vocab_private.delayed_answers a using(student_code,course_id) limit 5001
   )
   select case when (select count(*) from tests)>5000 or (select count(*) from answers)>5000
     then '{"overflow":true}'::jsonb else jsonb_build_object(
       'tests',coalesce((select jsonb_agg(to_jsonb(t)) from tests t),'[]'),
       'answers',coalesce((select jsonb_agg(to_jsonb(a)) from answers a),'[]')) end);
 end if;
 if op='assign_week4' then
   if ended is null or scheduled is null or extract(isodow from ended)<>5
      or scheduled not between ended+17 and ended+21
      or jsonb_typeof(packet->'students') is distinct from 'array'
      or jsonb_array_length(packet->'students') not between 1 and 100
      or exists(select from jsonb_array_elements(packet->'students') j where jsonb_typeof(j)<>'string')
      then raise exception 'invalid_delayed_date'; end if;
   if not exists(select from vocab_teacher.resources where (kind,name,issuer,subject)=('course',course,iss,sub))
      then raise exception 'teacher_denied'; end if;
   select document into assigned_doc from vocab_private.courses where id=course and version=ver and active;
   if not found or assigned_doc->>'scheduleRole' is distinct from 'delayed'
      or assigned_doc->>'studyWeekStart' is distinct from (ended-4)::text
      then raise exception 'invalid_delayed_version'; end if;
   for assigned_code in select distinct value from jsonb_array_elements_text(packet->'students') loop
     if not exists(select from vocab_teacher.resources where (kind,name,issuer,subject)=('student',assigned_code,iss,sub))
       then raise exception 'teacher_denied'; end if;
     insert into vocab_private.delayed_tests(student_code,course_id,course_version,end_date,regular_test_date)
       values(assigned_code,course,ver,ended,scheduled) on conflict do nothing;
     select * into assessment from vocab_private.delayed_tests
       where (student_code,course_id)=(assigned_code,course) for update;
     if (assessment.end_date,assessment.course_version,assessment.regular_test_date)
            is distinct from (ended,ver,scheduled) then
       if assessment.submitted_at is not null or assessment.regular_test_date is null
          or (assessment.end_date,assessment.course_version) is distinct from (ended,ver)
          or assessment.regular_test_date<today or scheduled<today
          or assessment.makeup_date is not null then raise exception 'delayed_assignment_conflict'; end if;
       update vocab_private.delayed_tests set regular_test_date=scheduled
         where (student_code,course_id)=(assigned_code,course);
     end if;
   end loop;
   insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'delayed_assign_week4',course);
   return 'true';
 end if;
 if not exists(select from vocab_teacher.resources where (kind,name,issuer,subject)=('course',course,iss,sub))
   or not exists(select from vocab_teacher.resources where (kind,name,issuer,subject)=('student',code,iss,sub)) then
   raise exception 'teacher_denied';
 end if;
 if op='assign' then
   if ended is null then raise exception 'invalid_delayed_date'; end if;
   if exists(select from vocab_private.courses where id=course and version=ver and document ? 'scheduleRole')
      then raise exception 'invalid_delayed_version'; end if;
   insert into vocab_private.delayed_tests(student_code,course_id,course_version,end_date)
   values(code,course,ver,ended) on conflict do nothing;
   select * into assessment from vocab_private.delayed_tests where (student_code,course_id)=(code,course);
   if assessment.regular_test_date is not null or (assessment.end_date,assessment.course_version) is distinct from (ended,ver) then raise exception 'delayed_assignment_conflict'; end if;
 elsif op='makeup' then
   update vocab_private.delayed_tests set makeup_date=makeup
     where (student_code,course_id)=(code,course) and submitted_at is null
       and makeup>=today and makeup>coalesce(regular_test_date,end_date+14);
   if not found then raise exception 'invalid_delayed_date'; end if;
 else raise exception 'invalid_operation';
 end if;
 insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'delayed_'||op,course);
 return 'true';
end
$$;
revoke all on function vocab_teacher.delayed(text,text,jsonb) from public,anon,authenticated;
grant execute on function vocab_teacher.delayed(text,text,jsonb) to vocab_teacher_runtime;
notify pgrst,'reload schema';
commit;
