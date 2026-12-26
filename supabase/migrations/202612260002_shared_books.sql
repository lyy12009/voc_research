begin;
create table vocab_teacher.shared_books (
 name text primary key check(name ~ '^[A-Za-z0-9_.-]{1,90}$'),
 revision integer not null check(revision>0),
 document jsonb not null check(jsonb_typeof(document)='array')
);
alter table vocab_teacher.shared_books enable row level security;
revoke all on vocab_teacher.shared_books from public,anon,authenticated,vocab_teacher_runtime;

alter function vocab_teacher.request(text,text,text,jsonb) rename to request_before_shared;
revoke all on function vocab_teacher.request_before_shared(text,text,text,jsonb)
 from public,anon,authenticated,vocab_teacher_runtime;

create function vocab_teacher.request(teacher_issuer text, teacher_subject text, operation text, packet jsonb)
returns jsonb language plpgsql security definer set search_path='' as $fn$
declare
 private_names jsonb;
 shared_record jsonb;
begin
 if packet->>'kind'='book' then
   if operation='list' then
     private_names:=vocab_teacher.request_before_shared(teacher_issuer,teacher_subject,operation,packet);
     return coalesce((select jsonb_agg(name order by name) from vocab_teacher.shared_books
                      where not (private_names ? name)), '[]'::jsonb) || private_names;
   elsif operation in ('read','save') then
     perform vocab_teacher.request_before_shared(teacher_issuer,teacher_subject,'authorize','{}');
     -- Preserve access to any private book predating a matching shared name.
     if not exists(select from vocab_teacher.documents d where d.kind='book' and d.name=packet->>'name'
        and d.issuer=teacher_issuer and d.subject=teacher_subject) then
       select jsonb_build_object('revision',revision,'document',document)
        into shared_record from vocab_teacher.shared_books where name=packet->>'name';
       if found then
         if operation='save' then raise exception 'shared_book_read_only'; end if;
         return shared_record;
       end if;
     end if;
   end if;
 end if;
 return vocab_teacher.request_before_shared(teacher_issuer,teacher_subject,operation,packet);
end
$fn$;
revoke all on function vocab_teacher.request(text,text,text,jsonb) from public,anon,authenticated;
grant execute on function vocab_teacher.request(text,text,text,jsonb) to vocab_teacher_runtime;
commit;
