--
-- PostgreSQL database dump
--


-- Dumped from database version 18.6 (Ubuntu 18.6-0ubuntu0.26.04.1)
-- Dumped by pg_dump version 18.6 (Ubuntu 18.6-0ubuntu0.26.04.1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: access_roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.access_roles (
    id character varying(36) NOT NULL,
    name character varying(100) NOT NULL,
    permissions json NOT NULL,
    scope character varying(20) NOT NULL,
    revision integer NOT NULL
);


--
-- Name: account_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.account_links (
    token_hash character varying(64) NOT NULL,
    purpose character varying(20) NOT NULL,
    user_id character varying(36),
    client_inn character varying(12),
    role_id character varying(36),
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    created_by character varying(36) NOT NULL
);


--
-- Name: clients; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.clients (
    inn character varying(12) NOT NULL,
    name character varying(500) NOT NULL,
    data json NOT NULL,
    manager_id character varying(36),
    revision integer DEFAULT 1 NOT NULL
);


--
-- Name: login_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.login_attempts (
    key character varying(64) NOT NULL,
    failures integer NOT NULL,
    last_at timestamp with time zone NOT NULL
);


--
-- Name: organization_grants; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.organization_grants (
    organization_id character varying(36) NOT NULL,
    user_id character varying(36) NOT NULL,
    issued_by character varying(36) NOT NULL,
    active boolean NOT NULL
);


--
-- Name: organization_visits; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.organization_visits (
    token_hash character varying(64) NOT NULL,
    organization_id character varying(36) NOT NULL,
    user_id character varying(36) NOT NULL,
    parent_session_hash character varying(64) NOT NULL,
    expires_at timestamp with time zone NOT NULL
);


--
-- Name: organizations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.organizations (
    id character varying(36) NOT NULL,
    inn character varying(12) NOT NULL,
    name character varying(200) NOT NULL,
    state character varying(20) NOT NULL,
    profile json NOT NULL,
    created_by character varying(36) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    invitation_hash character varying(64),
    invitation_expires timestamp with time zone
);


--
-- Name: sessions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sessions (
    token_hash character varying(64) NOT NULL,
    user_id character varying(36) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    csrf_token character varying(100) NOT NULL
);


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id character varying(36) NOT NULL,
    login character varying(120) NOT NULL,
    password_hash character varying(400) NOT NULL,
    display_name character varying(200) NOT NULL,
    role character varying(40) NOT NULL,
    active boolean NOT NULL,
    client_inn character varying(12),
    service_token_hash character varying(64),
    email character varying(320) DEFAULT ''::character varying NOT NULL,
    sender_emails json DEFAULT '[]'::json NOT NULL,
    role_id character varying(36),
    registration_status character varying(20) DEFAULT 'approved'::character varying NOT NULL,
    archived boolean DEFAULT false NOT NULL,
    document_profile json DEFAULT '{}'::json NOT NULL
);


--
-- Name: access_roles access_roles_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.access_roles
    ADD CONSTRAINT access_roles_name_key UNIQUE (name);


--
-- Name: access_roles access_roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.access_roles
    ADD CONSTRAINT access_roles_pkey PRIMARY KEY (id);


--
-- Name: account_links account_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_links
    ADD CONSTRAINT account_links_pkey PRIMARY KEY (token_hash);


--
-- Name: clients clients_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clients
    ADD CONSTRAINT clients_pkey PRIMARY KEY (inn);


--
-- Name: login_attempts login_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.login_attempts
    ADD CONSTRAINT login_attempts_pkey PRIMARY KEY (key);


--
-- Name: organization_grants organization_grants_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_grants
    ADD CONSTRAINT organization_grants_pkey PRIMARY KEY (organization_id, user_id);


--
-- Name: organization_visits organization_visits_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_visits
    ADD CONSTRAINT organization_visits_pkey PRIMARY KEY (token_hash);


--
-- Name: organizations organizations_inn_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_inn_key UNIQUE (inn);


--
-- Name: organizations organizations_invitation_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_invitation_hash_key UNIQUE (invitation_hash);


--
-- Name: organizations organizations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organizations
    ADD CONSTRAINT organizations_pkey PRIMARY KEY (id);


--
-- Name: sessions sessions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_pkey PRIMARY KEY (token_hash);


--
-- Name: users users_login_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_login_key UNIQUE (login);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: users users_service_token_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_service_token_hash_key UNIQUE (service_token_hash);


--
-- Name: account_links account_links_client_inn_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_links
    ADD CONSTRAINT account_links_client_inn_fkey FOREIGN KEY (client_inn) REFERENCES public.clients(inn);


--
-- Name: account_links account_links_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_links
    ADD CONSTRAINT account_links_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.access_roles(id);


--
-- Name: account_links account_links_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_links
    ADD CONSTRAINT account_links_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: clients fk_clients_manager; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.clients
    ADD CONSTRAINT fk_clients_manager FOREIGN KEY (manager_id) REFERENCES public.users(id);


--
-- Name: users fk_users_access_role; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_access_role FOREIGN KEY (role_id) REFERENCES public.access_roles(id);


--
-- Name: organization_grants organization_grants_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_grants
    ADD CONSTRAINT organization_grants_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id);


--
-- Name: organization_grants organization_grants_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_grants
    ADD CONSTRAINT organization_grants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: organization_visits organization_visits_organization_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_visits
    ADD CONSTRAINT organization_visits_organization_id_fkey FOREIGN KEY (organization_id) REFERENCES public.organizations(id);


--
-- Name: organization_visits organization_visits_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.organization_visits
    ADD CONSTRAINT organization_visits_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- Name: sessions sessions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sessions
    ADD CONSTRAINT sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);


--
-- PostgreSQL database dump complete
--



-- Sanitized identity data only; production credentials are excluded.

COPY public.access_roles ("id", "name", "permissions", "scope", "revision") FROM stdin;
role-admin	Администратор	["access.view", "audit.view", "catalog.import", "clients.approve", "clients.create", "clients.edit", "clients.invite", "clients.view", "documents.internal", "inbox.create", "inbox.view", "jobs.manage", "markups.edit", "markups.override", "markups.view", "organizations.view", "prices.override", "prices.view", "quotes.approve", "quotes.create", "quotes.edit", "quotes.send", "quotes.status", "quotes.view", "reports.export", "roles.create", "roles.delete", "roles.edit", "users.block", "users.create", "users.delete", "users.edit", "users.reset"]	all	1
role-manager	Менеджер	["clients.approve", "clients.create", "clients.edit", "clients.invite", "clients.view", "documents.internal", "inbox.create", "inbox.view", "markups.override", "markups.view", "prices.override", "prices.view", "quotes.approve", "quotes.create", "quotes.edit", "quotes.send", "quotes.status", "quotes.view"]	all	1
role-reader	Наблюдатель	["quotes.view", "clients.view"]	all	1
\.

COPY public.users ("id", "login", "password_hash", "display_name", "role", "active", "client_inn", "service_token_hash", "email", "sender_emails", "role_id", "registration_status", "archived", "document_profile") FROM stdin;
58012f3c-2d6c-40b7-8eb8-9a8bf009f4ac	admin	disabled	Администратор	owner	t	\N	\N		[]	\N	approved	f	{}
9a7a4d8d-db92-4def-b77f-88923c654044	test.manager	disabled	ТЕСТ Менеджер	manager	t	\N	\N		[]	role-manager	approved	f	{}
f6f72752-400b-4bcb-84f7-ff133f5a9c47	oreshin96@internet.ru	disabled	Орешин Дмитрий Павлович	manager	t	\N	\N	oreshin96@internet.ru	[]	role-admin	approved	f	{}
\.
