begin;
-- Additive forward migration. Existing records and legacy course protocols are retained.
create or replace function vocab_private.register_course(document jsonb) returns void
language plpgsql set search_path = '' as $$
begin
  if coalesce(document->>'id','') !~ '^[A-Za-z0-9_.-]{1,90}$'
    or coalesce(document->>'version','') !~ '^[A-Za-z0-9_.-]{1,90}$'
    or jsonb_typeof(document->'words') is distinct from 'array' then
    raise exception 'invalid_course';
  end if;
  if jsonb_array_length(document->'words') = 0 or exists (
    select 1 from jsonb_array_elements(document->'words') w
    where coalesce(w->>'id','') !~ '^[A-Za-z0-9_.-]{1,90}$'
      or vocab_private.norm(w->>'word') = ''
      or jsonb_typeof(w->'meanings') is distinct from 'object'
      or (w ? 'accepted' and jsonb_typeof(w->'accepted') is distinct from 'array')
  ) or (select count(distinct w->>'id') from jsonb_array_elements(document->'words') w) <> jsonb_array_length(document->'words') then
    raise exception 'invalid_words';
  end if;
  if document ? 'practiceStages' and (document->>'practiceStages' is distinct from 'four_stage_v1' or exists(
    select 1 from jsonb_array_elements(document->'words') w where coalesce(btrim(w->'meanings'->>'vi'),'')='')) then
    raise exception 'invalid_four_stage_course';
  end if;
  perform nullif(document->>'practiceOpenAt','')::timestamptz;
  insert into vocab_private.courses values (document->>'id', document->>'version', document, true);
end
$$;

create or replace function vocab_private.vocab_request_v1(packet jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  op text := packet->>'operation';
  requested_code text := packet->>'studentCode';
  course text := packet->>'courseId';
  ver text := packet->>'courseVersion';
  pin text := packet->>'pin';
  sid text := packet->>'sessionId';
  today date := (statement_timestamp() at time zone 'Asia/Taipei')::date;
  ack jsonb := jsonb_build_object('appVersion','0.3.11','protocol','supabase-v1','requestId',packet->>'requestId');
  account vocab_private.students%rowtype;
  limit_record vocab_private.attempt_limits%rowtype;
  daily_record vocab_private.daily%rowtype;
  course_record vocab_private.courses%rowtype;
  previous vocab_private.events%rowtype;
  batch jsonb := packet->'events';
  item jsonb;
  word jsonb;
  selected_word jsonb;
  four_stage boolean;
  submission text;
  correct boolean;
  ids jsonb := '[]'::jsonb;
  duplicate boolean;
  created boolean := false;
  finished boolean := false;
  submitted_count integer;
begin
  if op = 'version' then return ack || '{"ok":true,"fourStage":true}'::jsonb; end if;
  if packet->>'protocol' is distinct from 'supabase-v1' then
    return ack || '{"ok":false,"error":"protocol_update_required"}'::jsonb;
  end if;
  if octet_length(packet::text) > 240000 then
    return ack || '{"ok":false,"error":"payload_invalid","permanent":true}'::jsonb;
  end if;
  if coalesce(requested_code,'') !~ '^[A-Za-z0-9_-]{3,32}$' or pin is null or octet_length(pin) not between 8 and 72 then
    return ack || '{"ok":false,"error":"auth_failed"}'::jsonb;
  end if;

  select s.* into account from vocab_private.students s where s.code = requested_code and s.active;
  if not found then return ack || '{"ok":false,"error":"auth_failed"}'::jsonb; end if;
  insert into vocab_private.attempt_limits values (requested_code) on conflict do nothing;
  select a.* into limit_record from vocab_private.attempt_limits a where a.code = account.code for update;
  if limit_record.since <= now() - interval '15 minutes' and limit_record.failures > 0 then
    update vocab_private.attempt_limits a set failures = 0, since = now() where a.code = account.code;
    limit_record.failures := 0;
  end if;
  if limit_record.failures >= 12 then return ack || '{"ok":false,"error":"temporary_auth_lock"}'::jsonb; end if;
  if extensions.crypt(pin, account.pin_hash) <> account.pin_hash then
    update vocab_private.attempt_limits a set failures = failures + 1,
      since = case when failures = 0 then now() else since end where a.code = account.code;
    return ack || '{"ok":false,"error":"auth_failed"}'::jsonb;
  end if;
  if limit_record.failures > 0 then
    update vocab_private.attempt_limits a set failures = 0 where a.code = account.code;
  end if;

  begin
    if op in ('daily_status','daily_start') then
      if coalesce(course,'') !~ '^[A-Za-z0-9_.-]{1,90}$' then raise exception 'invalid_course'; end if;
      select d.* into daily_record from vocab_private.daily d
      where d.student_code = account.code and d.course_id = course and d.practice_date = today;
      if not found and op = 'daily_start' then
        if packet->>'practiceDate' is distinct from today::text then raise exception 'daily_date_changed'; end if;
        if coalesce(sid,'') !~ '^[A-Za-z0-9_-]{20,90}$' then raise exception 'invalid_session'; end if;
        if not exists (select 1 from vocab_private.courses c where c.id = course and c.version = ver and c.active) then
          raise exception 'course_not_registered';
        end if;
        if exists (select 1 from vocab_private.courses c where c.id = course and c.version = ver
                   and nullif(c.document->>'practiceOpenAt','')::timestamptz > now()) then
          raise exception 'practice_not_open';
        end if;
        insert into vocab_private.daily(student_code,course_id,practice_date,course_version,session_id)
          values (account.code,course,today,ver,sid) returning * into daily_record;
        created := true;
      end if;
      return ack || jsonb_build_object('ok',true,'created',created,'practiceDate',today,'courseId',course,
        'status',case when daily_record.session_id is null then 'not_started'
                      when daily_record.completed_at is null then 'in_progress' else 'completed' end,
        'courseVersion',coalesce(daily_record.course_version,''),
        'sessionId',case when daily_record.session_id = sid then sid else '' end);
    end if;

    if op is distinct from 'events' or jsonb_typeof(batch) is distinct from 'array' then raise exception 'invalid_batch'; end if;
    if jsonb_array_length(batch) not between 1 and 20 then raise exception 'invalid_batch'; end if;
    item := batch->0;
    course := item->>'courseId'; ver := item->>'courseVersion'; sid := item->>'sessionId';
    select d.* into daily_record from vocab_private.daily d where d.session_id = sid and d.student_code = account.code;
    if not found or daily_record.course_id is distinct from course or daily_record.course_version is distinct from ver then
      raise exception 'daily_session_mismatch';
    end if;
    select c.* into course_record from vocab_private.courses c where c.id = course and c.version = ver;
    four_stage := coalesce(course_record.document->>'practiceStages' = 'four_stage_v1',false);
    for item in select value from jsonb_array_elements(batch) loop
      if jsonb_typeof(item) is distinct from 'object' then raise exception 'invalid_event'; end if;
      item := item - array['pin','password','token','apikey','serviceRoleKey'];
      if item->>'studentCode' is distinct from account.code or item->>'courseId' is distinct from course
        or item->>'courseVersion' is distinct from ver or item->>'sessionId' is distinct from sid
        or item->>'practiceDate' is distinct from daily_record.practice_date::text then raise exception 'mixed_batch_scope'; end if;
      if coalesce(item->>'eventId','') !~ '^[A-Za-z0-9_.-]{1,90}$' or ids ? (item->>'eventId')
        or item->>'study' is distinct from 'vocab' or item->>'mode' is distinct from 'practice'
        or coalesce(item->>'stage','') not in ('card','match','cloze','system','audio')
        or coalesce(item->>'action','') not in ('session_start','stage_start','stage_pass','card_flip','card_audio','card_next','audio_play',
            'answer','round_end','speech_transcript','speech_error','session_complete') then raise exception 'invalid_event'; end if;
      ids := ids || jsonb_build_array(item->>'eventId');
      select e.* into previous from vocab_private.events e where e.event_id = item->>'eventId';
      duplicate := found;
      if duplicate and previous.payload is distinct from item then raise exception 'event_id_conflict'; end if;
      if duplicate then
        finished := finished or (item->>'action' = 'session_complete' and daily_record.completed_at is not null);
        continue;
      end if;
      if daily_record.completed_at is not null then raise exception 'daily_already_completed'; end if;
      if not course_record.active then raise exception 'course_not_active'; end if;
      if (item->>'stage'='audio' or item->>'action'='audio_play') and not four_stage then raise exception 'invalid_stage'; end if;
      if item->>'action'='audio_play' and item->>'stage' is distinct from 'audio' then raise exception 'invalid_event'; end if;
      if four_stage and item->>'action' in ('card_flip','card_audio','card_next','audio_play') then
        if not exists(select 1 from jsonb_array_elements(course_record.document->'words') w where w->>'id'=item->>'wordId') then raise exception 'word_not_registered'; end if;
        if item->>'action'='card_flip' and coalesce(item->>'face','') not in ('front','back') then raise exception 'invalid_event'; end if;
      end if;
      correct := null;
      if item->>'action' = 'answer' then
        select w into word from jsonb_array_elements(course_record.document->'words') w where w->>'id' = item->>'wordId';
        if not found then raise exception 'word_not_registered'; end if;
        if item->>'stage' = 'match' and item->>'questionType' = 'meaning_match' then
          if coalesce(word->'meanings'->>(item->>'meaningLanguage'),'') = '' then raise exception 'language_not_available'; end if;
          if four_stage then
            select w into selected_word from jsonb_array_elements(course_record.document->'words') w where w->>'id'=item->>'selectedWordId';
            if not found or vocab_private.norm(item->>'selected') is distinct from vocab_private.norm(selected_word->>'word') then raise exception 'invalid_selection'; end if;
            correct := item->>'selectedWordId' is not distinct from item->>'wordId';
          else
            correct := item->>'selectedWordId' is not distinct from item->>'wordId'
              and vocab_private.norm(item->>'selected') = vocab_private.norm(word->'meanings'->>(item->>'meaningLanguage'));
          end if;
        elsif four_stage and item->>'stage' = 'audio' and item->>'questionType' = 'audio_match' then
          select w into selected_word from jsonb_array_elements(course_record.document->'words') w where w->>'id'=item->>'selectedWordId';
          if not found or vocab_private.norm(item->>'selected') is distinct from vocab_private.norm(selected_word->>'word') then raise exception 'invalid_selection'; end if;
          correct := item->>'selectedWordId' is not distinct from item->>'wordId';
        elsif item->>'stage' = 'cloze' and item->>'questionType' = 'context_cloze' then
          if coalesce(item->>'submissionId','') !~ '^[A-Za-z0-9_-]{20,90}$' then raise exception 'invalid_submission'; end if;
          correct := vocab_private.norm(item->>'selected') <> '' and (
            vocab_private.norm(item->>'selected') = vocab_private.norm(word->>'word')
            or exists(select 1 from jsonb_array_elements_text(coalesce(word->'accepted','[]'::jsonb)) a
                      where vocab_private.norm(a) = vocab_private.norm(item->>'selected')));
        else raise exception 'invalid_question'; end if;
      end if;
      begin
        insert into vocab_private.events(event_id,session_id,correct_server,payload) values(item->>'eventId',sid,correct,item);
      exception when unique_violation then raise exception 'event_id_conflict';
      end;
      if item->>'action' = 'session_complete' then
        submission := item->>'submissionId';
        if item->>'stage' is distinct from 'cloze' or coalesce(submission,'') !~ '^[A-Za-z0-9_-]{20,90}$' then
          raise exception 'invalid_submission';
        end if;
        select count(*) into submitted_count from vocab_private.events e where e.session_id = sid
          and e.payload->>'questionType' = 'context_cloze' and e.payload->>'action' = 'answer' and e.payload->>'submissionId' = submission;
        if submitted_count <> jsonb_array_length(course_record.document->'words') or exists (
          select 1 from jsonb_array_elements(course_record.document->'words') w
          where not exists(select 1 from vocab_private.events e where e.session_id = sid and e.correct_server
            and e.payload->>'questionType' = 'meaning_match' and e.payload->>'wordId' = w->>'id')
          or not exists(select 1 from vocab_private.events e where e.session_id = sid and e.correct_server
            and e.payload->>'questionType' = 'context_cloze' and e.payload->>'wordId' = w->>'id'
            and e.payload->>'submissionId' = submission and e.payload->>'round' = item->>'round')
        ) or not exists(select 1 from vocab_private.events e where e.session_id = sid and e.payload->>'action' = 'stage_pass'
                       and e.payload->>'stage' = 'match')
          or not exists(select 1 from vocab_private.events e where e.session_id = sid and e.payload->>'action' = 'stage_pass'
                       and e.payload->>'stage' = 'cloze' and e.payload->>'submissionId' = submission) then
          raise exception 'daily_completion_not_verified';
        end if;
        if four_stage and (
          not exists(select 1 from vocab_private.events e where e.session_id=sid and e.payload->>'action'='stage_pass' and e.payload->>'stage'='audio')
          or exists(select 1 from jsonb_array_elements(course_record.document->'words') w where
            not exists(select 1 from vocab_private.events e where e.session_id=sid and e.correct_server and e.payload->>'questionType'='audio_match' and e.payload->>'wordId'=w->>'id')
            or not exists(select 1 from vocab_private.events e where e.session_id=sid and e.payload->>'stage'='audio' and e.payload->>'action'='audio_play' and e.payload->>'wordId'=w->>'id'))
          ) then raise exception 'daily_completion_not_verified'; end if;
        update vocab_private.daily d set completed_at = now() where d.session_id = sid returning * into daily_record;
        finished := true;
      end if;
    end loop;
    return ack || jsonb_build_object('ok',true,'eventIds',ids,
      'completedSessions',case when finished then jsonb_build_array(sid) else '[]'::jsonb end);
  exception when raise_exception then
    return ack || jsonb_build_object('ok',false,'error',sqlerrm,'permanent',op = 'events');
  end;
end
$$;


create or replace function vocab_teacher.research(teacher_issuer text, teacher_subject text, filters jsonb)
returns jsonb language plpgsql stable security definer set search_path = '' as $body$
declare
  date_from date := (filters->>'from')::date;
  date_to date := (filters->>'to')::date;
begin
  if not exists (select from vocab_teacher.identities i
    where i.issuer=teacher_issuer and i.subject=teacher_subject and i.active) then
    raise exception 'teacher_denied';
  end if;
  if date_from is null or date_to is null or date_to-date_from not between 0 and 365 then
    raise exception 'invalid_date_range';
  end if;

  return (with owned_daily as materialized (
    select d.* from vocab_private.daily d
    join vocab_teacher.resources c on (c.kind,c.name,c.issuer,c.subject)=('course',d.course_id,teacher_issuer,teacher_subject)
    join vocab_teacher.resources s on (s.kind,s.name,s.issuer,s.subject)=('student',d.student_code,teacher_issuer,teacher_subject)
    where d.practice_date between date_from and date_to
      and (nullif(filters->>'student','') is null or d.student_code=filters->>'student')
      and (nullif(filters->>'course','') is null or d.course_id=filters->>'course')
    order by d.practice_date,d.session_id limit 5001
  ), owned_events as (
    select d.student_code,d.course_id,d.course_version,d.practice_date,d.session_id,
      e.event_id,e.received_at,e.correct_server,e.payload->>'stage' as stage,
      e.payload->>'action' as action,e.payload->>'mode' as mode,
      e.payload->>'clientTime' as client_time,e.payload->>'selected' as selected,
      e.payload->>'attempt' as attempt,e.payload->>'wordAttempt' as word_attempt,
      e.payload->>'firstAttempt' as first_attempt,e.payload->>'sequence' as sequence,
      e.payload->>'wordErrorCount' as word_error_count,
      e.payload->>'submissionId' as submission_id,e.payload->>'questionType' as question_type,
      e.payload->>'elapsedSessionMs' as elapsed_session_ms,
      e.payload->>'elapsedMatchMs' as elapsed_match_ms,
      e.payload->>'elapsedClozeRoundMs' as elapsed_cloze_round_ms,
      e.payload->>'selectionLatencyMs' as selection_latency_ms,
      e.payload->>'meaningLanguage' as meaning_language,
      e.payload->>'face' as face,
      e.payload->>'cardElapsedMs' as card_elapsed_ms,
      e.payload->>'selectedWordId' as selected_word_id,
      e.payload->>'inputMethod' as input_method,e.payload->>'wordId' as word_id,
      w.item->>'word' as target_word,w.item->'accepted' as accepted,
      coalesce(w.item->>'category','unknown') as category,
      case when e.payload->>'questionType'='context_cloze' and w.item is not null
           then vocab_private.norm(e.payload->>'selected')=vocab_private.norm(w.item->>'word') end as target_hit
    from owned_daily d
    join vocab_private.events e using(session_id)
    join vocab_private.courses v on (v.id,v.version)=(d.course_id,d.course_version)
    left join lateral (select item from jsonb_array_elements(v.document->'words') item
      where item->>'id'=e.payload->>'wordId') w on true
    where (nullif(filters->>'word','') is null or filters->>'word' in (w.item->>'word',e.payload->>'wordId'))
      and (nullif(filters->>'category','') is null or (w.item is not null and coalesce(w.item->>'category','unknown')=filters->>'category'))
    order by d.practice_date,e.received_at,e.event_id limit 5001
  ), scoped_words as (
    select distinct v.id as course_id,v.version as course_version,item->>'id' as word_id,
      item->>'word' as target_word,item->'accepted' as accepted,coalesce(item->>'category','unknown') as category
    from vocab_private.courses v
    join vocab_teacher.resources c on (c.kind,c.name,c.issuer,c.subject)=('course',v.id,teacher_issuer,teacher_subject)
    cross join lateral jsonb_array_elements(v.document->'words') item
    where (nullif(filters->>'course','') is null or v.id=filters->>'course')
      and (nullif(filters->>'student','') is null or exists (
        select from owned_daily d where (d.course_id,d.course_version)=(v.id,v.version)
      ))
      and (nullif(filters->>'word','') is null or filters->>'word' in (item->>'word',item->>'id'))
      and (nullif(filters->>'category','') is null or coalesce(item->>'category','unknown')=filters->>'category')
    order by 1,2,3 limit 5001
  )
  select case when (select count(*) from owned_daily)>5000 or (select count(*) from owned_events)>5000
      or (select count(*) from scoped_words)>5000 then '{"overflow":true}'::jsonb
    else jsonb_build_object(
    'sessions',coalesce((select jsonb_agg(to_jsonb(d) order by practice_date,session_id) from owned_daily d),'[]'),
    'events',coalesce((select jsonb_agg(to_jsonb(e) order by practice_date,received_at,event_id) from owned_events e),'[]'),
    'words',coalesce((select jsonb_agg(to_jsonb(w) order by course_id,course_version,word_id) from scoped_words w),'[]')
  ) end);
end
$body$;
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
       e.payload->>'meaningLanguage' as meaning_language,
       e.payload->>'face' as face,
       e.payload->>'cardElapsedMs' as card_elapsed_ms,
       e.payload->>'selectedWordId' as selected_word_id,
       e.payload->>'sequence' as sequence,
       e.payload->>'selectionLatencyMs' as selection_latency_ms,
       e.payload->>'elapsedMatchMs' as elapsed_match_ms,
       e.payload->>'elapsedClozeRoundMs' as elapsed_cloze_round_ms,
       e.payload->>'firstAttempt' as first_attempt,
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

create function vocab_teacher.draft_catalog(teacher_issuer text, teacher_subject text, filters jsonb)
returns jsonb language plpgsql stable security definer set search_path='' as $$
begin
 if not exists(select 1 from vocab_teacher.identities i where i.issuer=teacher_issuer and i.subject=teacher_subject and i.active) then raise exception 'teacher_denied'; end if;
 return (select coalesce(jsonb_agg(jsonb_build_object('name',d.name,'title',d.document#>>'{meta,title}',
   'book',coalesce(d.document#>>'{lesson,冊}',split_part(d.document->>'lesson_key','｜',1)),
   'lesson',coalesce(d.document#>>'{lesson,課}',split_part(d.document->>'lesson_key','｜',2)),
   'saved_date',to_char(d.created_at at time zone 'Asia/Taipei','YYYY-MM-DD')) order by d.created_at desc),'[]'::jsonb)
 from (select distinct on (name) name,document,created_at from vocab_teacher.documents
 where issuer=teacher_issuer and subject=teacher_subject and kind='draft' order by name,revision desc limit 500) d);
end
$$;
create function vocab_teacher.four_stage_ready(teacher_issuer text, teacher_subject text, filters jsonb)
returns boolean language plpgsql stable security definer set search_path='' as $$
begin
 if not exists(select 1 from vocab_teacher.identities i where i.issuer=teacher_issuer and i.subject=teacher_subject and i.active) then raise exception 'teacher_denied'; end if;
 return true;
end
$$;
revoke all on function vocab_teacher.draft_catalog(text,text,jsonb), vocab_teacher.four_stage_ready(text,text,jsonb) from public, anon, authenticated;
grant execute on function vocab_teacher.draft_catalog(text,text,jsonb), vocab_teacher.four_stage_ready(text,text,jsonb) to vocab_teacher_runtime;
notify pgrst,'reload schema';
commit;
