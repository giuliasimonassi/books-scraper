-- Books scraped from https://books.toscrape.com/
-- Writes come only from the Python importer using the service-role key.

create table if not exists public.books (
    id                bigint generated always as identity primary key,
    upc               text        not null,
    title             text        not null,
    description       text,
    category          text,
    category_url      text,
    product_type      text,
    price_excl_tax    numeric(10, 2),
    price_incl_tax    numeric(10, 2),
    tax               numeric(10, 2),
    currency          char(3),
    availability_text text,
    in_stock          boolean,
    stock_quantity    integer,
    rating            smallint,
    number_of_reviews integer,
    source_url        text        not null,
    image_url         text,
    extra_data        jsonb       not null default '{}'::jsonb,
    scraped_at        timestamptz not null,
    created_at        timestamptz not null default now(),

    constraint books_upc_key        unique (upc),
    constraint books_source_url_key unique (source_url),

    constraint books_upc_not_blank      check (btrim(upc) <> ''),
    constraint books_title_not_blank    check (btrim(title) <> ''),
    constraint books_rating_range       check (rating is null or rating between 1 and 5),
    constraint books_price_excl_nonneg  check (price_excl_tax is null or price_excl_tax >= 0),
    constraint books_price_incl_nonneg  check (price_incl_tax is null or price_incl_tax >= 0),
    constraint books_tax_nonneg         check (tax is null or tax >= 0),
    constraint books_stock_nonneg       check (stock_quantity is null or stock_quantity >= 0),
    constraint books_reviews_nonneg     check (number_of_reviews is null or number_of_reviews >= 0),
    constraint books_currency_iso       check (currency is null or currency ~ '^[A-Z]{3}$'),
    constraint books_source_url_http    check (source_url ~ '^https?://'),
    constraint books_image_url_http     check (image_url is null or image_url ~ '^https?://'),
    constraint books_extra_data_object  check (jsonb_typeof(extra_data) = 'object')
);

comment on table  public.books            is 'Books scraped from books.toscrape.com; upserted by UPC.';
comment on column public.books.scraped_at is 'UTC time of the latest successful scrape of this book.';
comment on column public.books.created_at is 'When the row was first inserted; preserved on updates.';
comment on column public.books.extra_data is 'Additional product attributes exposed by the site.';

create index if not exists books_category_idx on public.books (category);

-- created_at must never change after insert, even if an update tries to set it.
create or replace function public.books_preserve_created_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.created_at := old.created_at;
    return new;
end;
$$;

drop trigger if exists books_preserve_created_at on public.books;
create trigger books_preserve_created_at
    before update on public.books
    for each row execute function public.books_preserve_created_at();

-- Row-level security on, no policies: anon and authenticated clients get nothing.
-- The service role bypasses RLS, which is what the importer uses.
alter table public.books enable row level security;

revoke all on table public.books from anon, authenticated;
grant select, insert, update, delete on table public.books to service_role;
