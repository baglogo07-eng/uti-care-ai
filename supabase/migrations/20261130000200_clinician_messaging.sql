-- Store clinician assignments, private messages, and audit metadata. Expose guarded RPCs
-- in place of direct table access.

begin;

alter table public.encounters drop constraint encounters_visit_status_check;
alter table public.encounters add constraint encounters_visit_status_check
    check (visit_status in ('in_progress', 'screening_stopped', 'submitted', 'awaiting_patient'));

create table u_screen_private.encounter_clinicians (
    encounter_id uuid primary key references public.encounters (encounter_id) on delete cascade,
    clinician_user_id uuid not null references auth.users (id) on delete cascade,
    assigned_at timestamptz not null default now()
);

create table u_screen_private.visit_messages (
    message_id uuid primary key default gen_random_uuid(),
    encounter_id uuid not null references public.encounters (encounter_id) on delete cascade,
    sender_user_id uuid not null,
    sender_role text not null check (sender_role in ('clinician', 'patient')),
    client_message_id uuid not null,
    body text not null check (char_length(btrim(body)) between 1 and 4000),
    created_at timestamptz not null default now(),
    recipient_read_at timestamptz,
    unique (encounter_id, sender_user_id, client_message_id)
);
create index visit_messages_thread_idx
    on u_screen_private.visit_messages (encounter_id, created_at desc, message_id desc);
create index visit_messages_unread_idx
    on u_screen_private.visit_messages (encounter_id, sender_role)
    where recipient_read_at is null;

-- Keep audit metadata independent of message content and account deletion.
create table u_screen_private.visit_audit_events (
    event_id uuid primary key default gen_random_uuid(),
    encounter_id uuid not null,
    actor_user_id uuid not null,
    action text not null,
    subject_id uuid,
    affected_count integer,
    created_at timestamptz not null default now()
);
create index visit_audit_events_encounter_idx
    on u_screen_private.visit_audit_events (encounter_id, created_at desc);

alter table u_screen_private.encounter_clinicians enable row level security;
alter table u_screen_private.visit_messages enable row level security;
alter table u_screen_private.visit_audit_events enable row level security;

revoke all on table u_screen_private.encounter_clinicians, u_screen_private.visit_messages,
    u_screen_private.visit_audit_events from public, anon, authenticated, service_role;

create function u_screen_private.staff_role(p_user_id uuid)
returns text
language sql stable security definer set search_path = '' as $$
    select u.raw_app_meta_data ->> 'role' from auth.users u
    where u.id = p_user_id and u.raw_app_meta_data ->> 'role' in ('clinician', 'admin');
$$;
revoke all on function u_screen_private.staff_role(uuid) from public, anon, authenticated, service_role;

create function u_screen_private.can_use_visit_thread(p_encounter_id uuid, p_side text)
returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (
        select 1 from public.encounters e
        where e.encounter_id = p_encounter_id
          and e.patient_user_id is not null
          and e.visit_status in ('submitted', 'awaiting_patient', 'screening_stopped')
          and (
              (p_side = 'patient' and e.patient_user_id = u_screen_private.current_patient_id())
              or (p_side = 'clinician' and u_screen_private.staff_role(auth.uid()) is not null
                 and exists (select 1 from u_screen_private.encounter_clinicians c
                             where c.encounter_id = e.encounter_id and c.clinician_user_id = auth.uid()))
          )
    );
$$;
revoke all on function u_screen_private.can_use_visit_thread(uuid, text)
    from public, anon, authenticated, service_role;

create function public.assign_encounter_clinician(p_encounter_id uuid, p_clinician_user_id uuid)
returns boolean
language plpgsql security definer set search_path = '' as $$
begin
    if u_screen_private.staff_role(auth.uid()) is distinct from 'admin' then
        raise exception 'Visit assignment is unavailable' using errcode = '42501';
    end if;

    perform 1 from public.encounters e where e.encounter_id = p_encounter_id
        and e.patient_user_id is not null and e.visit_status in ('submitted', 'awaiting_patient', 'screening_stopped')
        for update;
    if not found or u_screen_private.staff_role(auth.uid()) is distinct from 'admin'
        or u_screen_private.staff_role(p_clinician_user_id) is null then
        raise exception 'Visit assignment is unavailable' using errcode = '42501';
    end if;

    insert into u_screen_private.encounter_clinicians as current_assignment (encounter_id, clinician_user_id)
    values (p_encounter_id, p_clinician_user_id)
    on conflict (encounter_id) do update
        set clinician_user_id = excluded.clinician_user_id, assigned_at = now()
        where current_assignment.clinician_user_id <> excluded.clinician_user_id;

    if found then
        insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
        values (p_encounter_id, auth.uid(), 'clinician_assigned', p_clinician_user_id);
    end if;
    return true;
end;
$$;

create function public.visit_message_thread(p_encounter_id uuid, p_side text, p_before uuid default null)
returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
    boundary timestamptz;
    visit_status text;
    messages jsonb;
    can_send boolean;
begin
    if not u_screen_private.can_use_visit_thread(p_encounter_id, p_side) then
        raise exception 'Visit messages are unavailable' using errcode = '42501';
    end if;
    if p_before is not null then
        select m.created_at into boundary from u_screen_private.visit_messages m
        where m.encounter_id = p_encounter_id and m.message_id = p_before;
        if not found then
            raise exception 'Message page is unavailable' using errcode = '22023';
        end if;
    end if;
    select e.visit_status into visit_status from public.encounters e where e.encounter_id = p_encounter_id;
    select exists (
        select 1 from u_screen_private.encounter_clinicians c
        where c.encounter_id = p_encounter_id and u_screen_private.staff_role(c.clinician_user_id) is not null
    ) into can_send;
    select coalesce(jsonb_agg(to_jsonb(m) order by m.created_at desc, m.message_id desc), '[]'::jsonb)
    into messages
    from (
        select m.message_id, m.sender_role, m.body, m.created_at, m.recipient_read_at
        from u_screen_private.visit_messages m
        where m.encounter_id = p_encounter_id
            and (p_before is null or (m.created_at, m.message_id) < (boundary, p_before))
        order by m.created_at desc, m.message_id desc
        limit 51
    ) m;
    return jsonb_build_object('visit_status', visit_status, 'messages', messages, 'can_send', can_send);
end;
$$;

create function public.send_visit_message(
    p_encounter_id uuid, p_side text, p_client_message_id uuid, p_body text
)
returns uuid
language plpgsql security definer set search_path = '' as $$
declare
    v_message_id uuid;
begin
    if not u_screen_private.can_use_visit_thread(p_encounter_id, p_side) then
        raise exception 'Visit messages are unavailable' using errcode = '42501';
    end if;
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    if not u_screen_private.can_use_visit_thread(p_encounter_id, p_side) then
        raise exception 'Visit messages are unavailable' using errcode = '42501';
    end if;
    if not exists (select 1 from u_screen_private.encounter_clinicians c
                   where c.encounter_id = p_encounter_id
                     and u_screen_private.staff_role(c.clinician_user_id) is not null) then
        raise exception 'Visit messaging has no assigned clinician' using errcode = '42501';
    end if;
    if p_client_message_id is null or coalesce(char_length(btrim(p_body)), 0) not between 1 and 4000 then
        raise exception 'Invalid message' using errcode = '22023';
    end if;

    insert into u_screen_private.visit_messages (encounter_id, sender_user_id, sender_role, client_message_id, body)
    values (p_encounter_id, auth.uid(), p_side, p_client_message_id, btrim(p_body))
    on conflict (encounter_id, sender_user_id, client_message_id) do nothing
    returning message_id into v_message_id;

    if not found then
        select m.message_id into v_message_id from u_screen_private.visit_messages m
        where m.encounter_id = p_encounter_id and m.sender_user_id = auth.uid()
            and m.client_message_id = p_client_message_id;
        return v_message_id;
    end if;

    update public.encounters set visit_status = case when p_side = 'clinician' then 'awaiting_patient' else 'submitted' end
    where encounter_id = p_encounter_id and visit_status in ('submitted', 'awaiting_patient')
        and not exists (select 1 from public.safety_screenings s
                        where s.encounter_id = p_encounter_id and s.status in ('URGENT', 'EMERGENCY'));

    insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
    values (p_encounter_id, auth.uid(), 'message_sent', v_message_id);
    return v_message_id;
end;
$$;

create function public.mark_visit_messages_read(p_encounter_id uuid, p_side text, p_message_ids uuid[])
returns integer
language plpgsql security definer set search_path = '' as $$
declare
    v_count integer;
begin
    if not u_screen_private.can_use_visit_thread(p_encounter_id, p_side) then
        raise exception 'Visit messages are unavailable' using errcode = '42501';
    end if;
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    if not u_screen_private.can_use_visit_thread(p_encounter_id, p_side) then
        raise exception 'Visit messages are unavailable' using errcode = '42501';
    end if;
    if p_message_ids is null or cardinality(p_message_ids) > 50 then
        raise exception 'Invalid message selection' using errcode = '22023';
    end if;

    update u_screen_private.visit_messages set recipient_read_at = now()
    where encounter_id = p_encounter_id and sender_role <> p_side and recipient_read_at is null
        and message_id = any(p_message_ids);
    get diagnostics v_count = row_count;

    if v_count > 0 then
        insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, affected_count)
        values (p_encounter_id, auth.uid(), 'messages_read', v_count);
    end if;
    return v_count;
end;
$$;

create function public.patient_unread_visits()
returns table (encounter_id uuid, unread_count bigint)
language sql stable security definer set search_path = '' as $$
    select e.encounter_id, count(*) as unread_count
    from public.encounters e join u_screen_private.visit_messages m using (encounter_id)
    where e.patient_user_id = (select u_screen_private.current_patient_id())
      and m.sender_role = 'clinician' and m.recipient_read_at is null
    group by e.encounter_id;
$$;

revoke all on function public.assign_encounter_clinician(uuid, uuid), public.visit_message_thread(uuid, text, uuid),
    public.send_visit_message(uuid, text, uuid, text), public.mark_visit_messages_read(uuid, text, uuid[]),
    public.patient_unread_visits() from public, anon, authenticated, service_role;
grant execute on function public.assign_encounter_clinician(uuid, uuid), public.visit_message_thread(uuid, text, uuid),
    public.send_visit_message(uuid, text, uuid, text), public.mark_visit_messages_read(uuid, text, uuid[]),
    public.patient_unread_visits() to authenticated;

notify pgrst, 'reload schema';
commit;
