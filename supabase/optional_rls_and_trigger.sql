-- Optional Supabase SQL Editor setup for auth trigger and Row-Level Security (RLS).
-- Run this AFTER `alembic upgrade head` if you want Supabase auth.users signups to
-- eagerly populate public.profiles and enforce RLS for direct PostgREST access.

create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles (id, email, display_name)
  values (
    new.id,
    coalesce(new.email, ''),
    coalesce(new.raw_user_meta_data ->> 'display_name', split_part(coalesce(new.email, 'user'), '@', 1))
  )
  on conflict (id) do update
    set email = excluded.email,
        display_name = coalesce(nullif(excluded.display_name, ''), public.profiles.display_name);
  return new;
end;
$$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute procedure public.handle_new_user();

alter table public.profiles enable row level security;
alter table public.documents enable row level security;
alter table public.document_collaborators enable row level security;

create policy "Profiles readable by authenticated users"
  on public.profiles for select
  to authenticated
  using (true);

create policy "Users can update own profile"
  on public.profiles for update
  to authenticated
  using (auth.uid() = id);

create policy "Documents readable by owner or collaborator"
  on public.documents for select
  to authenticated
  using (
    owner_id = auth.uid()
    or exists (
      select 1 from public.document_collaborators dc
      where dc.document_id = id and dc.user_id = auth.uid()
    )
  );

create policy "Owners can insert documents"
  on public.documents for insert
  to authenticated
  with check (owner_id = auth.uid());

create policy "Owners and editors can update documents"
  on public.documents for update
  to authenticated
  using (
    owner_id = auth.uid()
    or exists (
      select 1 from public.document_collaborators dc
      where dc.document_id = id and dc.user_id = auth.uid() and dc.role = 'editor'
    )
  );

create policy "Owners can delete documents"
  on public.documents for delete
  to authenticated
  using (owner_id = auth.uid());

create policy "Collaborators visible to owner and self"
  on public.document_collaborators for select
  to authenticated
  using (
    user_id = auth.uid()
    or exists (
      select 1 from public.documents d
      where d.id = document_id and d.owner_id = auth.uid()
    )
  );

create policy "Owners manage collaborators"
  on public.document_collaborators for all
  to authenticated
  using (
    exists (
      select 1 from public.documents d
      where d.id = document_id and d.owner_id = auth.uid()
    )
  )
  with check (
    exists (
      select 1 from public.documents d
      where d.id = document_id and d.owner_id = auth.uid()
    )
  );
