-- Provide paginated staff inbox and completed-visit projections scoped to each assigned
-- clinician.

begin;

create index encounter_clinicians_assigned_idx
    on u_screen_private.encounter_clinicians (clinician_user_id, encounter_id);

create function public.clinician_message_inbox(p_offset integer, p_limit integer)
returns table (
    encounter_id uuid, first_name text, last_name text, visit_status text,
    last_message_at timestamptz, unread_count bigint
)
language plpgsql stable security definer set search_path = '' as $$
begin
    if u_screen_private.staff_role(auth.uid()) is null then
        raise exception 'Clinician inbox is unavailable' using errcode = '42501';
    end if;
    if p_offset is null or p_offset not between 0 and 200000
        or p_limit is null or p_limit not between 1 and 51 then
        raise exception 'Invalid inbox page' using errcode = '22023';
    end if;

    return query
    select e.encounter_id, e.first_name, e.last_name, e.visit_status,
        messages.last_message_at, messages.unread_count
    from u_screen_private.encounter_clinicians a
    join public.encounters e on e.encounter_id = a.encounter_id
    cross join lateral (
        select max(m.created_at) as last_message_at,
            count(*) filter (where m.sender_role = 'patient' and m.recipient_read_at is null) as unread_count
        from u_screen_private.visit_messages m
        where m.encounter_id = e.encounter_id
    ) messages
    where a.clinician_user_id = auth.uid()
      and u_screen_private.can_use_visit_thread(e.encounter_id, 'clinician')
      and (e.visit_status <> 'completed' or messages.last_message_at is not null)
    order by (messages.unread_count > 0) desc, messages.last_message_at desc nulls last,
        e.created_at desc, e.encounter_id
    limit p_limit offset p_offset;
end;
$$;

create function public.clinician_completed_visits(p_offset integer, p_limit integer)
returns table (
    encounter_id uuid, first_name text, last_name text, approved_at timestamptz, decision text
)
language plpgsql stable security definer set search_path = '' as $$
begin
    if u_screen_private.staff_role(auth.uid()) is null then
        raise exception 'Completed visits are unavailable' using errcode = '42501';
    end if;
    if p_offset is null or p_offset not between 0 and 200000
        or p_limit is null or p_limit not between 1 and 51 then
        raise exception 'Invalid completed visits page' using errcode = '22023';
    end if;

    return query
    select e.encounter_id, e.first_name, e.last_name, r.approved_at, r.decision
    from u_screen_private.encounter_clinicians a
    join public.encounters e on e.encounter_id = a.encounter_id
    join u_screen_private.visit_reviews r on r.encounter_id = e.encounter_id
    where a.clinician_user_id = auth.uid()
      and u_screen_private.can_review_visit(e.encounter_id)
      and e.visit_status = 'completed'
      and r.approved_at is not null and r.decision in ('no_prescription', 'simulated_prescription')
    order by r.approved_at desc, e.encounter_id
    limit p_limit offset p_offset;
end;
$$;

revoke all on function public.clinician_message_inbox(integer, integer),
    public.clinician_completed_visits(integer, integer) from public, anon, authenticated, service_role;
grant execute on function public.clinician_message_inbox(integer, integer),
    public.clinician_completed_visits(integer, integer) to authenticated;

notify pgrst, 'reload schema';
commit;
