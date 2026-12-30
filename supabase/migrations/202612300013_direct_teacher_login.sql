begin;
-- New teacher accounts are usable immediately after creation, with a randomly generated
-- temporary password and a self-service first-login password change. Existing students,
-- teacher scopes, changed passwords and teaching/research records are untouched.
-- Migrate pending accounts only. Never undo an explicit administrator disable.
update vocab_teacher.local_teacher_credentials a
set enabled=true,activation_hash=null,activation_expires=null
where a.needs_activation
  and (a.enabled or not exists(
    select 1 from vocab_teacher.audit log
    where log.issuer=a.owner_issuer and log.subject=a.owner_subject
      and log.action='local_teacher_disable' and log.resource=a.username
  ));
alter table vocab_teacher.local_teacher_credentials alter column enabled set default true;

create or replace function vocab_teacher.local_teacher_admin(iss text, sub text, op text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uname text := lower(btrim(packet->>'username'));
  cname text;
  initial_pw text;
  new_accounts jsonb := '[]'::jsonb;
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
        select a.username,a.enabled,a.needs_activation,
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
      -- Issue a private random temporary password once, with no separate activation.
      initial_pw := 'Vt9-' || encode(extensions.gen_random_bytes(12),'hex');
      insert into vocab_teacher.local_teacher_credentials(username,owner_issuer,owner_subject,password_hash,enabled,needs_activation)
        values(uname,iss,sub,extensions.crypt(initial_pw,extensions.gen_salt('bf',10)),true,true);
      new_accounts := new_accounts || jsonb_build_array(jsonb_build_object('username',uname,'initial_password',initial_pw));
      insert into vocab_teacher.local_teacher_class_grants(username,class_name)
        select uname, value from (select distinct value from jsonb_array_elements_text(class_list)) c;
      insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'local_teacher_create',uname);
    end loop;
    return jsonb_build_object('created',jsonb_array_length(new_accounts),'accounts',new_accounts);
  end if;
  if not exists(select 1 from vocab_teacher.local_teacher_credentials a where a.username=uname
      and (a.owner_issuer,a.owner_subject)=(iss,sub)) then raise exception 'teacher_denied'; end if;
  if op='reset_password' then
    initial_pw := 'Vt9-' || encode(extensions.gen_random_bytes(12),'hex');
    update vocab_teacher.local_teacher_credentials a set enabled=true,needs_activation=true,
      password_hash=extensions.crypt(initial_pw,extensions.gen_salt('bf',10)),
      activation_hash=null,activation_expires=null,failures=0,blocked_until=null
      where a.username=uname;
    delete from vocab_teacher.local_teacher_sessions s where s.username=uname;
    insert into vocab_teacher.audit(issuer,subject,action,resource) values(iss,sub,'local_teacher_reset_password',uname);
    return jsonb_build_object('username',uname,'initial_password',initial_pw);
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

create or replace function vocab_teacher.local_teacher_auth(uname_arg text, op text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
  uname text := lower(btrim(uname_arg));
  cred vocab_teacher.local_teacher_credentials%rowtype;
  pw text := packet->>'password';
  new_pw text := packet->>'new_password';
  token text;
  good boolean;
begin
  if op not in ('login','change_password') or coalesce(uname,'') !~ '^[a-z][a-z0-9_-]{7,31}$'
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
  if not coalesce(good,false) then
    update vocab_teacher.local_teacher_credentials a set failures=cred.failures+1,
      blocked_until=case when cred.failures+1>=5 then now()+interval '10 minutes' end
      where a.username=uname;
    return '{"ok":false,"error":"invalid_login"}'::jsonb;
  end if;
  if op='change_password' then
    if new_pw is null or char_length(new_pw)<12 or octet_length(new_pw)>72
      or btrim(new_pw)<>new_pw or lower(new_pw)=uname or new_pw=pw
      or new_pw !~ '[[:alpha:]]' or new_pw !~ '[0-9]' then
      return '{"ok":false,"error":"invalid_new_password"}'::jsonb;
    end if;
    update vocab_teacher.local_teacher_credentials a set password_hash=extensions.crypt(new_pw,extensions.gen_salt('bf',10)),
      needs_activation=false,activation_hash=null,activation_expires=null,failures=0,blocked_until=null where a.username=uname;
    delete from vocab_teacher.local_teacher_sessions s where s.username=uname;
    insert into vocab_teacher.audit(issuer,subject,action,resource) values('urn:vocabresearch:local-teacher',uname,'change_password','');
    cred.needs_activation := false;
  end if;
  if cred.needs_activation then
    update vocab_teacher.local_teacher_credentials a set failures=0,blocked_until=null where a.username=uname;
    return '{"ok":false,"error":"password_change_required"}'::jsonb;
  end if;
  update vocab_teacher.local_teacher_credentials a set failures=0,blocked_until=null where a.username=uname;
  delete from vocab_teacher.local_teacher_sessions s where s.username=uname and s.expires_at<=now();
  token := encode(extensions.gen_random_bytes(32),'hex');
  insert into vocab_teacher.local_teacher_sessions values(extensions.digest(token,'sha256'),uname,now()+interval '8 hours');
  insert into vocab_teacher.audit(issuer,subject,action,resource) values('urn:vocabresearch:local-teacher',uname,'login','');
  return jsonb_build_object('ok',true,'token',token);
end
$$;

-- Reassert the existing restricted runtime boundary; no new grants.
revoke all on function vocab_teacher.local_teacher_admin(text,text,text,jsonb),
  vocab_teacher.local_teacher_auth(text,text,jsonb) from public,anon,authenticated;
grant execute on function vocab_teacher.local_teacher_admin(text,text,text,jsonb),
  vocab_teacher.local_teacher_auth(text,text,jsonb) to vocab_teacher_runtime;
commit;
