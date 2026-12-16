-- Reusable demographics are separate from the clinical encounter snapshot.
begin;

alter table public.encounters add column visit_reason text not null default 'uti'
    check (visit_reason = 'uti');

create table public.patient_profiles (
    user_id uuid primary key references auth.users(id) on delete cascade,
    first_name varchar(254) not null check (char_length(btrim(first_name)) > 0),
    middle_name varchar(254) check (char_length(btrim(middle_name)) > 0),
    last_name varchar(254) not null check (char_length(btrim(last_name)) > 0),
    preferred_name varchar(254) check (char_length(btrim(preferred_name)) > 0),
    date_of_birth date not null check (date_of_birth <= current_date),
    sex_assigned_at_birth varchar(254) check (char_length(btrim(sex_assigned_at_birth)) > 0),
    gender_identity varchar(254) check (char_length(btrim(gender_identity)) > 0),
    pronouns varchar(254) check (char_length(btrim(pronouns)) > 0),
    email varchar(254) not null check (char_length(btrim(email)) > 0),
    phone varchar(254) not null check (char_length(btrim(phone)) > 0),
    street varchar(254) not null check (char_length(btrim(street)) > 0),
    unit varchar(254) check (char_length(btrim(unit)) > 0),
    city varchar(254) not null check (char_length(btrim(city)) > 0),
    state varchar(254) not null check (char_length(btrim(state)) > 0),
    zip_code varchar(254) not null check (char_length(btrim(zip_code)) > 0),
    emergency_name varchar(254) check (char_length(btrim(emergency_name)) > 0),
    emergency_relationship varchar(254) check (char_length(btrim(emergency_relationship)) > 0),
    emergency_phone varchar(254) check (char_length(btrim(emergency_phone)) > 0),
    insurance_company varchar(254) check (char_length(btrim(insurance_company)) > 0),
    insurance_plan varchar(254) check (char_length(btrim(insurance_plan)) > 0),
    member_id varchar(254) check (char_length(btrim(member_id)) > 0),
    group_number varchar(254) check (char_length(btrim(group_number)) > 0),
    policyholder_name varchar(254) check (char_length(btrim(policyholder_name)) > 0),
    policyholder_relationship varchar(254) check (char_length(btrim(policyholder_relationship)) > 0),
    check (sex_assigned_at_birth in ('male', 'female', 'prefer_not_to_answer'))
);
alter table public.patient_profiles enable row level security;
revoke all on public.patient_profiles from public, anon, authenticated, service_role;
grant select, insert, update on public.patient_profiles to authenticated;
create policy patient_profile_read on public.patient_profiles for select to authenticated
    using (user_id = (select u_screen_private.current_patient_id()));
create policy patient_profile_create on public.patient_profiles for insert to authenticated
    with check (user_id = (select u_screen_private.current_patient_id()));
create policy patient_profile_update on public.patient_profiles for update to authenticated
    using (user_id = (select u_screen_private.current_patient_id()))
    with check (user_id = (select u_screen_private.current_patient_id()));

notify pgrst, 'reload schema';
commit;
