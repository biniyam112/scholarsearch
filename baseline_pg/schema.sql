-- PostgreSQL full-text baseline schema (T19, DESIGN.md §8.4).
--
-- Same cleaned fields as the Elasticsearch load (scholarsearch.ingest.clean),
-- plus a generated weighted tsvector so keyword search is a pure SQL baseline to
-- compare against ES. docker-compose runs this at init to create the table; the
-- loader (load.py) drops the indexes for a fast bulk COPY and recreates exactly
-- the CREATE INDEX statements below afterwards.

CREATE TABLE IF NOT EXISTS papers (
    arxiv_id         text PRIMARY KEY,
    title            text NOT NULL,
    abstract         text NOT NULL DEFAULT '',
    authors          text[] NOT NULL DEFAULT '{}',
    categories       text[] NOT NULL DEFAULT '{}',
    primary_category text,
    groups           text[] NOT NULL DEFAULT '{}',
    year             integer,
    -- weighted: title is rank A, abstract rank B (matches the ES title^ boost intent)
    tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
        setweight(to_tsvector('english', coalesce(abstract, '')), 'B')
    ) STORED
);

-- Full-text: GIN on the generated tsvector (the keyword query path).
CREATE INDEX IF NOT EXISTS papers_tsv_gin ON papers USING gin (tsv);
-- Facets: GIN on the category array for `GROUP BY unnest(categories)` / filters.
CREATE INDEX IF NOT EXISTS papers_categories_gin ON papers USING gin (categories);
-- Year filter/facet.
CREATE INDEX IF NOT EXISTS papers_year_btree ON papers (year);
