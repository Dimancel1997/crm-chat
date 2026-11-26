INSERT INTO public.organizations (id, inn, name, state, profile, created_by, created_at)
VALUES
    (
        'org-alpha-001',
        '7701000001',
        'ООО Альфа',
        'active',
        '{}'::json,
        (SELECT id FROM public.users WHERE login = 'admin' LIMIT 1),
        NOW()
    ),
    (
        'org-beta-002',
        '7702000002',
        'ООО Бета',
        'active',
        '{}'::json,
        (SELECT id FROM public.users WHERE login = 'admin' LIMIT 1),
        NOW()
    )
ON CONFLICT DO NOTHING;

INSERT INTO public.organization_grants (organization_id, user_id, issued_by, active)
VALUES
    (
        'org-alpha-001',
        (SELECT id FROM public.users WHERE login = 'admin' LIMIT 1),
        (SELECT id FROM public.users WHERE login = 'admin' LIMIT 1),
        TRUE
    ),
    (
        'org-alpha-001',
        (SELECT id FROM public.users WHERE login = 'test.manager' LIMIT 1),
        (SELECT id FROM public.users WHERE login = 'admin' LIMIT 1),
        TRUE
    ),
    (
        'org-beta-002',
        (SELECT id FROM public.users WHERE login = 'oreshin96@internet.ru' LIMIT 1),
        (SELECT id FROM public.users WHERE login = 'admin' LIMIT 1),
        TRUE
    )
ON CONFLICT DO NOTHING;
