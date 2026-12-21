begin;
-- Local teacher credentials are separate from student accounts and OIDC administrators.
-- No existing role, course, student, event or document is changed by this migration.
create table vocab_teacher.local_teacher_credentials (
  username text primary key check (username ~ '^[a-z][a-z0-9_-]{7,31}$'),
  owner_issuer text not null,
  owner_subject text not null,
  password_hash text not null,
  enabled boolean not null default false,
  needs_activation boolean not null default true,
  activation_hash text,
  activation_expires timestamptz,
  failures integer not null default 0,
  blocked_until timestamptz,
  created_at timestamptz not null default now(),
  foreign key(owner_issuer,owner_subject) references vocab_teacher.account_operators(issuer,subject)
);
create table vocab_teacher.local_teacher_class_grants (
  username text not null references vocab_teacher.local_teacher_credentials(username),
  class_name text not null,
  primary key (username,class_name)
);
create table vocab_teacher.local_teacher_sessions (
  token_hash bytea primary key,
  username text not null references vocab_teacher.local_teacher_credentials(username),
  expires_at timestamptz not null
);
alter table vocab_teacher.local_teacher_credentials enable row level security;
alter table vocab_teacher.local_teacher_class_grants enable row level security;
alter table vocab_teacher.local_teacher_sessions enable row level security;
revoke all on vocab_teacher.local_teacher_credentials,vocab_teacher.local_teacher_class_grants,vocab_teacher.local_teacher_sessions
  from public,anon,authenticated,vocab_teacher_runtime;

create function vocab_teacher.local_teacher_admin(iss text, sub text, op text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uname text := lower(btrim(packet->>'username'));
  cname text;
  activation text;
  class_list jsonb;
begin
  if not exists(select 1 from vocab_teacher.account_operators a join vocab_teacher.identities i using(issuer,subject)
    where (a.issuer,a.subject)=(iss,sub) and i.active) then raise exception 'teacher_denied'; end if;
  if op='list' then
    return jsonb_build_object(
      'classes',coalesce((select jsonb_agg(c.class_name order by c.class_name) from (
        select distinct sc.class_name from vocab_teacher.student_classes sc
        join vocab_teacher.resources r on (r.kind,r.name,r.issuer,r.subject)=('student',sc.student_code,iss,sub)
      ) c),'[]'::jsonb),
      'teachers',coalesce((select jsonb_agg(to_jsonb(t) order by t.username) from (
        select a.username,a.enabled,a.needs_activation,a.activation_expires,
          coalesce((select jsonb_agg(g.class_name order by g.class_name)
            from vocab_teacher.local_teacher_class_grants g where g.username=a.username),'[]'::jsonb) as classes
        from vocab_teacher.local_teacher_credentials a where (a.owner_issuer,a.owner_subject)=(iss,sub)
      ) t),'[]'::jsonb));
  end if;
  if op='create' then
    if jsonb_typeof(packet->'usernames') is distinct from 'array' or jsonb_typeof(packet->'classes') is distinct from 'array'
      then raise exception 'invalid_teacher_account'; end if;
    if jsonb_array_length(packet->'usernames') not between 1 and 50
      or jsonb_array_length(packet->'classes') not between 1 and 50
      or exists(select 1 from jsonb_array_elements(packet->'usernames') j where jsonb_typeof(j)<>'string')
      or exists(select 1 from jsonb_array_elements(packet->'classes') j where jsonb_typeof(j)<>'string')
      then raise exception 'invalid_teacher_account'; end if;
    class_list := packet->'classes';
    for cname in select distinct value from jsonb_array_elements_text(class_list) loop
      if not exists(select 1 from vocab_teacher.student_classes sc
        join vocab_teacher.resources r on (r.kind,r.name,r.issuer,r.subject)=('student',sc.student_code,iss,sub)
        where sc.class_name=cname) then raise exception 'invalid_teacher_class'; end if;
    end loop;
    for uname in select lower(btrim(value)) from jsonb_array_elements_text(packet->'usernames') loop
      if uname !~ '^[a-z][a-z0-9_-]{7,31}$' then raise exception 'invalid_teacher_account'; end if;
      -- Initial password is the username, but credentials CANNOT be used until an administrator
      -- issues a random activation code and the teacher replaces the initial password.
      insert into vocab_teacher.local_teacher_credentials(username,owner_issuer,owner_subject,password_hash)
        values(uname,iss,sub,extensions.crypt(uname,extensions.gen_salt('bf',10)));
      insert into vocab_teacher.local_teacher_class_grants(username,class_name)
        select uname, value from (select distinct value from jsonb_array_elements_text(class_list)) c;
      insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'local_teacher_create',uname);
    end loop;
    return to_jsonb(jsonb_array_length(packet->'usernames'));
  end if;
  if not exists(select 1 from vocab_teacher.local_teacher_credentials a where a.username=uname
      and (a.owner_issuer,a.owner_subject)=(iss,sub)) then raise exception 'teacher_denied'; end if;
  if op='prepare_activation' then
    activation := encode(extensions.gen_random_bytes(16),'hex');
    update vocab_teacher.local_teacher_credentials a set enabled=true,needs_activation=true,
      password_hash=extensions.crypt(uname,extensions.gen_salt('bf',10)),
      activation_hash=extensions.crypt(activation,extensions.gen_salt('bf',10)),
      activation_expires=now()+interval '48 hours',failures=0,blocked_until=null
      where a.username=uname;
    delete from vocab_teacher.local_teacher_sessions s where s.username=uname;
    insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'local_teacher_prepare_activation',uname);
    return jsonb_build_object('username',uname,'activation_code',activation,'valid_hours',48);
  elsif op='disable' then
    update vocab_teacher.local_teacher_credentials a set enabled=false,activation_hash=null,activation_expires=null
      where a.username=uname;
    delete from vocab_teacher.local_teacher_sessions s where s.username=uname;
    insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'local_teacher_disable',uname);
    return 'true'::jsonb;
  end if;
  raise exception 'invalid_operation';
exception when unique_violation then
  raise exception 'teacher_account_exists';
end
$$;

create function vocab_teacher.local_teacher_auth(uname_arg text, op text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uname text := lower(btrim(uname_arg));
  cred vocab_teacher.local_teacher_credentials%rowtype;
  pw text := packet->>'password';
  new_pw text := packet->>'new_password';
  activation text := lower(btrim(packet->>'activation_code'));
  token text;
  good boolean;
begin
  if op not in ('login','activate') or coalesce(uname,'') !~ '^[a-z][a-z0-9_-]{7,31}$'
     or pw is null or octet_length(pw)>72 or char_length(pw)<8 then
     return '{"ok":false,"error":"invalid_login"}'::jsonb; end if;
  select * into cred from vocab_teacher.local_teacher_credentials a where a.username=uname for update;
  if not found or not cred.enabled or not exists(select 1 from vocab_teacher.account_operators a
    join vocab_teacher.identities i using(issuer,subject)
    where (a.issuer,a.subject)=(cred.owner_issuer,cred.owner_subject) and i.active) then
    return '{"ok":false,"error":"invalid_login"}'::jsonb;
  end if;
  if cred.blocked_until>now() then return '{"ok":false,"error":"try_later"}'::jsonb; end if;
  if cred.blocked_until is not null then cred.failures:=0; end if;
  good := extensions.crypt(pw,cred.password_hash)=cred.password_hash;
  if op='activate' then
    good := good and cred.needs_activation and cred.activation_expires>now()
      and coalesce(activation,'') ~ '^[0-9a-f]{32}$'
      and cred.activation_hash is not null
      and extensions.crypt(activation,cred.activation_hash)=cred.activation_hash;
  end if;
  if not coalesce(good,false) then
    update vocab_teacher.local_teacher_credentials a set failures=cred.failures+1,
      blocked_until=case when cred.failures+1>=5 then now()+interval '10 minutes' end
      where a.username=uname;
    return '{"ok":false,"error":"invalid_login"}'::jsonb;
  end if;
  if op='activate' then
    if new_pw is null or char_length(new_pw)<12 or octet_length(new_pw)>72
      or btrim(new_pw)<>new_pw or lower(new_pw)=uname or new_pw=pw
      or new_pw !~ '[[:alpha:]]' or new_pw !~ '[0-9]' then
      return '{"ok":false,"error":"invalid_new_password"}'::jsonb;
    end if;
    update vocab_teacher.local_teacher_credentials a set password_hash=extensions.crypt(new_pw,extensions.gen_salt('bf',10)),
      needs_activation=false,activation_hash=null,activation_expires=null,failures=0,blocked_until=null where a.username=uname;
    delete from vocab_teacher.local_teacher_sessions s where s.username=uname;
    insert into vocab_teacher.audit(issuer,subject,action,resource) values('urn:vocabresearch:local-teacher',uname,'activate','');
    return '{"ok":true,"activated":true}'::jsonb;
  end if;
  if cred.needs_activation then return '{"ok":false,"error":"activation_required"}'::jsonb; end if;
  update vocab_teacher.local_teacher_credentials a set failures=0,blocked_until=null where a.username=uname;
  delete from vocab_teacher.local_teacher_sessions s where s.username=uname and s.expires_at<=now();
  token := encode(extensions.gen_random_bytes(32),'hex');
  insert into vocab_teacher.local_teacher_sessions values(extensions.digest(token,'sha256'),uname,now()+interval '8 hours');
  insert into vocab_teacher.audit(issuer,subject,action,resource) values('urn:vocabresearch:local-teacher',uname,'login','');
  return jsonb_build_object('ok',true,'token',token);
end
$$;

-- Only the server runtime can call these functions. Every delegated request checks the token,
-- owner and assigned classes again. Only a small list of operations can delegate to the
-- existing owner workspace, so all courses remain visible to the original research administrator.
create function vocab_teacher.local_teacher_request(token_arg text, op text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  cred vocab_teacher.local_teacher_credentials%rowtype;
  result jsonb;
  requested_class text := nullif(packet->>'class_name','');
  from_day date;
  to_day date;
  session_arg text := packet->>'session_id';
begin
  if coalesce(token_arg,'') !~ '^[0-9a-f]{64}$' then raise exception 'teacher_denied'; end if;
  select a.* into cred from vocab_teacher.local_teacher_credentials a
    join vocab_teacher.local_teacher_sessions s on s.username=a.username
    join vocab_teacher.account_operators o on (o.issuer,o.subject)=(a.owner_issuer,a.owner_subject)
    join vocab_teacher.identities i on (i.issuer,i.subject)=(o.issuer,o.subject)
  where s.token_hash=extensions.digest(token_arg,'sha256') and s.expires_at>now()
    and a.enabled and not a.needs_activation and i.active for share of a,i;
  if not found then raise exception 'teacher_denied'; end if;
  if op='logout' then
    delete from vocab_teacher.local_teacher_sessions s where s.token_hash=extensions.digest(token_arg,'sha256');
    return 'true'::jsonb;
  elsif op='authorize' then
    return jsonb_build_object('username',cred.username,'classes',coalesce((
      select jsonb_agg(g.class_name order by g.class_name) from vocab_teacher.local_teacher_class_grants g
      where g.username=cred.username),'[]'::jsonb));
  elsif op='draft_catalog' then
    return vocab_teacher.draft_catalog(cred.owner_issuer,cred.owner_subject,'{}'::jsonb);
  elsif op='four_stage_ready' then
    return to_jsonb(vocab_teacher.four_stage_ready(cred.owner_issuer,cred.owner_subject,'{}'::jsonb));
  elsif (op in ('read','list') and packet->>'kind' in ('book','draft'))
      or (op='save' and packet->>'kind'='draft') or op='course' then
    result:=vocab_teacher.request(cred.owner_issuer,cred.owner_subject,op,packet);
  elsif op='practice' then
    -- Max 31 days per query. Class and student-ownership joins are enforced by the database.
    from_day := (packet->>'date_from')::date;
    to_day := (packet->>'date_to')::date;
    if from_day is null or to_day is null or to_day<from_day or to_day-from_day>30
      then raise exception 'invalid_teacher_date'; end if;
    if requested_class is not null and not exists(select 1 from vocab_teacher.local_teacher_class_grants g
      where g.username=cred.username and g.class_name=requested_class) then raise exception 'teacher_denied'; end if;
    select jsonb_build_object('sessions',coalesce(jsonb_agg(to_jsonb(q)) filter(where q.row_num<=500),'[]'::jsonb),
      'truncated',count(*)>500) into result from (
      select sc.class_name,d.student_code,d.course_id,d.course_version,d.practice_date,d.session_id,
        d.started_at,d.completed_at,
        (select count(*) from vocab_private.events e where e.session_id=d.session_id and e.correct_server is false) incorrect_answers,
        row_number() over(order by d.practice_date desc,d.started_at desc,d.session_id) row_num
      from vocab_private.daily d
      join vocab_teacher.student_classes sc on sc.student_code=d.student_code
      join vocab_teacher.local_teacher_class_grants g on (g.username,g.class_name)=(cred.username,sc.class_name)
      join vocab_teacher.resources r on (r.kind,r.name,r.issuer,r.subject)=('student',d.student_code,cred.owner_issuer,cred.owner_subject)
      where d.practice_date between from_day and to_day and (requested_class is null or sc.class_name=requested_class)
        and (nullif(packet->>'student_code','') is null or d.student_code=packet->>'student_code')
      order by d.practice_date desc,d.started_at desc,d.session_id limit 501
    ) q;
  elsif op='answers' then
    if not exists(select 1 from vocab_private.daily d
      join vocab_teacher.student_classes sc on sc.student_code=d.student_code
      join vocab_teacher.local_teacher_class_grants g on (g.username,g.class_name)=(cred.username,sc.class_name)
      join vocab_teacher.resources r on (r.kind,r.name,r.issuer,r.subject)=('student',d.student_code,cred.owner_issuer,cred.owner_subject)
      where d.session_id=session_arg) then raise exception 'teacher_denied'; end if;
    select coalesce(jsonb_agg(to_jsonb(q)),'[]'::jsonb) into result from (
      select e.received_at as recorded_at,e.payload->>'stage' as stage,e.payload->>'action' as action,
        e.payload->>'wordId' as word_id,e.payload->>'selected' as selected,e.correct_server as correct
      from vocab_private.events e where e.session_id=session_arg
        and e.payload->>'action' in ('answer','card_flip','card_audio','audio_play')
      order by e.received_at,e.event_id limit 5000
    ) q;
  else
    raise exception 'teacher_denied';
  end if;
  insert into vocab_teacher.audit(issuer,subject,action,resource)
    values('urn:vocabresearch:local-teacher',cred.username,'local_'||op,
      case when op='course' then coalesce(packet#>>'{document,id}','')
           when op='save' then coalesce(packet->>'name','') else '' end);
  return result;
end
$$;

revoke all on function vocab_teacher.local_teacher_admin(text,text,text,jsonb),
  vocab_teacher.local_teacher_auth(text,text,jsonb),vocab_teacher.local_teacher_request(text,text,jsonb)
  from public,anon,authenticated;
grant execute on function vocab_teacher.local_teacher_admin(text,text,text,jsonb),
  vocab_teacher.local_teacher_auth(text,text,jsonb),vocab_teacher.local_teacher_request(text,text,jsonb)
  to vocab_teacher_runtime;
commit;
