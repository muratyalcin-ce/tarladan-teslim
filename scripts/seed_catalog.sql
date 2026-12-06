INSERT INTO public.catalog_products (name, unit)
VALUES
    ('Domates', 'kg'),
    ('Salatalık', 'kg'),
    ('Marul', 'adet')
ON CONFLICT (name) DO NOTHING;
