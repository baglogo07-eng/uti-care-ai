-- Add patient ownership and encounter status. Use narrow column grants and owner policies
-- for patient history.

begin;

alter table public.encounters
    add column patient_user_id uuid references auth.users (id) on delete set null,
    add column visit_status text not null default 'in_progress'
        check (visit_status in ('in_progress', 'screening_stopped', 'submitted'));

create index encounters_patient_history_idx
    on public.encounters (patient_user_id, created_at desc, encounter_id);

create unique index encounters_one_open_patient_visit_idx
    on public.encounters (patient_user_id)
    where patient_user_id is not null and visit_status = 'in_progress';

create schema u_screen_private;
revoke all on schema u_screen_private from public;
grant usage on schema u_screen_private to authenticated;

-- Keep every submitted form key, including forms that resume an open encounter.
-- Old retries therefore still resolve to the original encounter after it closes.
create table u_screen_private.patient_intake_requests (
    patient_user_id uuid not null references auth.users (id) on delete cascade,
    request_id uuid not null,
    encounter_id uuid not null references public.encounters (encounter_id) on delete cascade,
    primary key (patient_user_id, request_id)
);
revoke all on table u_screen_private.patient_intake_requests from public, anon, authenticated;
alter table u_screen_private.patient_intake_requests enable row level security;

create function u_screen_private.current_patient_id()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
    select u.id
    from auth.users as u
    where u.id = auth.uid()
      and u.email_confirmed_at is not null
      and coalesce(u.raw_app_meta_data ->> 'role', 'patient') = 'patient';
$$;
revoke all on function u_screen_private.current_patient_id() from public, anon, authenticated;
grant execute on function u_screen_private.current_patient_id() to authenticated;

-- Existing guest and staff routes use Flask's server-only service client.
-- Keep raw patient and clinical tables off the authenticated Data API.
revoke all on table public.patient_id, public.safety_screenings, public.uti_symptoms,
    public.interview_messages, public.soap_notes, public.encounters
    from public, anon, authenticated;

grant select, insert, update, delete on table public.patient_id, public.safety_screenings,
    public.uti_symptoms, public.interview_messages, public.soap_notes, public.encounters
    to service_role;

alter table public.patient_id enable row level security;
alter table public.safety_screenings enable row level security;
alter table public.uti_symptoms enable row level security;
alter table public.interview_messages enable row level security;
alter table public.soap_notes enable row level security;
alter table public.encounters enable row level security;

grant select (encounter_id, created_at, visit_status, patient_user_id)
    on public.encounters to authenticated;

create policy patient_encounter_read
    on public.encounters for select to authenticated
    using (patient_user_id = (select u_screen_private.current_patient_id()));

-- An existing permissive policy cannot broaden access to other patients' rows.
create policy patient_encounter_owner_required
    on public.encounters as restrictive for select to authenticated
    using (patient_user_id = (select u_screen_private.current_patient_id()));

create function public.start_patient_encounter(
    p_request_id uuid, p_first_name text, p_last_name text, p_age integer
)
returns table (
    encounter_id uuid, visit_status text, screening_status text, symptoms_complete boolean
)
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_user_id uuid := u_screen_private.current_patient_id();
    v_patient_id uuid;
    v_encounter_id uuid;
begin
    if v_user_id is null then
        raise exception 'Patient authentication required' using errcode = '42501';
    end if;

    if p_request_id is null or p_age is null or p_age not between 18 and 64
        or coalesce(char_length(btrim(p_first_name)), 0) not between 1 and 200
        or coalesce(char_length(btrim(p_last_name)), 0) not between 1 and 200
    then
        raise exception 'Invalid intake information' using errcode = '22023';
    end if;

    -- Serialize intake requests for this account, including concurrent tabs.
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(v_user_id::text, 0));

    select r.encounter_id into v_encounter_id
    from u_screen_private.patient_intake_requests as r
    where r.patient_user_id = v_user_id and r.request_id = p_request_id;

    if v_encounter_id is null then
        select e.encounter_id into v_encounter_id
        from public.encounters as e
        where e.patient_user_id = v_user_id and e.visit_status = 'in_progress';

        if v_encounter_id is null then
            insert into public.patient_id as p (first_name, last_name, patient_age)
            values (btrim(p_first_name), btrim(p_last_name), p_age)
            returning p.patient_id into v_patient_id;

            insert into public.encounters as e (patient_id, patient_user_id, first_name, last_name, patient_age)
            values (v_patient_id, v_user_id, btrim(p_first_name), btrim(p_last_name), p_age)
            returning e.encounter_id into v_encounter_id;
        end if;

        insert into u_screen_private.patient_intake_requests (patient_user_id, request_id, encounter_id)
        values (v_user_id, p_request_id, v_encounter_id);
    end if;

    return query
    select e.encounter_id, e.visit_status,
        (
            select s.status from public.safety_screenings as s
            where s.encounter_id = e.encounter_id
            order by s.created_at desc, s.safety_screenid desc limit 1
        ),
        exists (select 1 from public.uti_symptoms as u where u.encounter_id = e.encounter_id)
    from public.encounters as e
    where e.encounter_id = v_encounter_id and e.patient_user_id = v_user_id;
end;
$$;
revoke all on function public.start_patient_encounter(uuid, text, text, integer)
    from public, anon, authenticated;
grant execute on function public.start_patient_encounter(uuid, text, text, integer) to authenticated;

create function u_screen_private.update_patient_visit_status()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    update public.encounters
    set visit_status = tg_argv[0]
    where encounter_id = new.encounter_id and patient_user_id is not null and visit_status = 'in_progress';
    return new;
end;
$$;
revoke all on function u_screen_private.update_patient_visit_status() from public, anon, authenticated;

create trigger update_patient_visit_after_safety_screening
    after insert on public.safety_screenings for each row
    when (new.status in ('URGENT', 'EMERGENCY'))
    execute function u_screen_private.update_patient_visit_status('screening_stopped');

create trigger update_patient_visit_after_soap_note
    after insert on public.soap_notes for each row
    execute function u_screen_private.update_patient_visit_status('submitted');

notify pgrst, 'reload schema';
commit;
