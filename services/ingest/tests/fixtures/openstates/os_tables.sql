-- The Open States tables the backfill reads, as the 2026-11 schema dump defines them
-- (https://data.openstates.org/postgres/schema/2026-11-schema.pgdump), moved from public to os.
-- Tests only. Production gets these tables from scripts/openstates/restore-dump.sh.

CREATE TABLE os.opencivicdata_jurisdiction (
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    extras jsonb NOT NULL,
    id character varying(300) NOT NULL,
    name character varying(300) NOT NULL,
    url character varying(2000) NOT NULL,
    classification character varying(50) NOT NULL,
    division_id character varying(300),
    latest_bill_update timestamp with time zone NOT NULL,
    latest_people_update timestamp with time zone NOT NULL
);

CREATE TABLE os.opencivicdata_legislativesession (
    id uuid NOT NULL,
    identifier character varying(100) NOT NULL,
    name character varying(300) NOT NULL,
    classification character varying(100) NOT NULL,
    start_date character varying(10) NOT NULL,
    end_date character varying(10) NOT NULL,
    jurisdiction_id character varying(300) NOT NULL,
    active boolean NOT NULL
);

CREATE TABLE os.opencivicdata_organization (
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    extras jsonb NOT NULL,
    id character varying(53) NOT NULL,
    name character varying(300) NOT NULL,
    classification character varying(100) NOT NULL,
    jurisdiction_id character varying(300),
    parent_id character varying(53),
    links jsonb NOT NULL,
    sources jsonb NOT NULL,
    other_names jsonb NOT NULL
);

CREATE TABLE os.opencivicdata_bill (
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    extras jsonb NOT NULL,
    id character varying(45) NOT NULL,
    identifier character varying(100) NOT NULL,
    title text NOT NULL,
    classification text[] NOT NULL,
    subject text[] NOT NULL,
    from_organization_id character varying(53),
    legislative_session_id uuid NOT NULL,
    first_action_date character varying(25),
    latest_action_date character varying(25),
    latest_action_description text NOT NULL,
    latest_passage_date character varying(25),
    citations jsonb NOT NULL
);

CREATE TABLE os.opencivicdata_billaction (
    id uuid NOT NULL,
    description text NOT NULL,
    date character varying(25) NOT NULL,
    classification text[] NOT NULL,
    "order" integer NOT NULL,
    bill_id character varying(45) NOT NULL,
    organization_id character varying(53) NOT NULL,
    CONSTRAINT opencivicdata_billaction_order_check CHECK (("order" >= 0))
);

CREATE TABLE os.opencivicdata_billactionrelatedentity (
    id uuid NOT NULL,
    name character varying(2000) NOT NULL,
    entity_type character varying(20) NOT NULL,
    action_id uuid NOT NULL,
    organization_id character varying(53),
    person_id character varying(47)
);

CREATE TABLE os.opencivicdata_voteevent (
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    extras jsonb NOT NULL,
    id character varying(45) NOT NULL,
    identifier character varying(300) NOT NULL,
    motion_text text NOT NULL,
    motion_classification text[] NOT NULL,
    start_date character varying(25) NOT NULL,
    result character varying(50) NOT NULL,
    bill_id character varying(45),
    bill_action_id uuid,
    legislative_session_id uuid NOT NULL,
    organization_id character varying(53) NOT NULL,
    "order" integer NOT NULL,
    dedupe_key character varying(500),
    CONSTRAINT opencivicdata_voteevent_order_check CHECK (("order" >= 0))
);

CREATE TABLE os.opencivicdata_votecount (
    id uuid NOT NULL,
    option character varying(50) NOT NULL,
    value integer NOT NULL,
    vote_event_id character varying(45) NOT NULL,
    CONSTRAINT opencivicdata_votecount_value_check CHECK ((value >= 0))
);

CREATE TABLE os.opencivicdata_personvote (
    id uuid NOT NULL,
    option character varying(50) NOT NULL,
    voter_name character varying(300) NOT NULL,
    note text NOT NULL,
    vote_event_id character varying(45) NOT NULL,
    voter_id character varying(47)
);

-- Bill versions and their links (K-47, decision 0057). Not in the 2026-11 schema copy above:
-- the columns follow openstates-core's BillVersion and BillVersionLink models
-- (openstates/data/models/bill.py and base.py: RelatedBase, MimetypeLinkBase).
CREATE TABLE os.opencivicdata_billversion (
    id uuid NOT NULL,
    note character varying(300) NOT NULL,
    date character varying(10) NOT NULL,
    extras jsonb NOT NULL,
    bill_id character varying(45) NOT NULL,
    classification character varying(100) NOT NULL
);

CREATE TABLE os.opencivicdata_billversionlink (
    id uuid NOT NULL,
    media_type character varying(100) NOT NULL,
    url character varying(2000) NOT NULL,
    version_id uuid NOT NULL
);

CREATE TABLE os.opencivicdata_billsponsorship (
    id uuid NOT NULL,
    name character varying(2000) NOT NULL,
    entity_type character varying(20) NOT NULL,
    "primary" boolean NOT NULL,
    classification character varying(100) NOT NULL,
    bill_id character varying(45) NOT NULL,
    organization_id character varying(53),
    person_id character varying(47)
);

CREATE TABLE os.opencivicdata_relatedbill (
    id uuid NOT NULL,
    identifier character varying(100) NOT NULL,
    legislative_session character varying(100) NOT NULL,
    relation_type character varying(100) NOT NULL,
    bill_id character varying(45) NOT NULL,
    related_bill_id character varying(45)
);
