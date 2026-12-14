CREATE SCHEMA IF NOT EXISTS edf;
SET search_path TO edf, public;
CREATE TABLE IF NOT EXISTS users (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, username text UNIQUE NOT NULL, password_hash text NOT NULL,
 role text NOT NULL CHECK(role IN ('admin','supervisor')), active boolean NOT NULL DEFAULT true,
 failures integer NOT NULL DEFAULT 0, locked_until timestamptz, version integer NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS clients (code text PRIMARY KEY, fantasy text NOT NULL, conflict boolean NOT NULL, available boolean NOT NULL DEFAULT true);
CREATE TABLE IF NOT EXISTS assets (asset_id text PRIMARY KEY, sku text NOT NULL, serial text NOT NULL, description text NOT NULL, client_code text NOT NULL, state text NOT NULL, conflict boolean NOT NULL, variants jsonb NOT NULL, available boolean NOT NULL DEFAULT true);
CREATE INDEX IF NOT EXISTS assets_serial_idx ON assets(serial);
CREATE TABLE IF NOT EXISTS carts (user_id bigint REFERENCES users(id), asset_id text REFERENCES assets(asset_id), operation text NOT NULL CHECK(operation IN ('Comodato','Contracomodato','Baja')), entered_code text NOT NULL DEFAULT '', reason text NOT NULL DEFAULT '', snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(user_id, asset_id));
CREATE TABLE IF NOT EXISTS requests (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, user_id bigint NOT NULL REFERENCES users(id), username text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL DEFAULT 'Pendiente' CHECK(status IN ('Pendiente','Procesada','Cancelada')));
CREATE TABLE IF NOT EXISTS request_items (request_id bigint REFERENCES requests(id), asset_id text REFERENCES assets(asset_id), operation text NOT NULL CHECK(operation IN ('Comodato','Contracomodato','Baja')), snapshot jsonb NOT NULL, pending boolean NOT NULL DEFAULT true, PRIMARY KEY(request_id,asset_id));
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_asset ON request_items(asset_id) WHERE pending;
CREATE TABLE IF NOT EXISTS audit (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, user_id bigint REFERENCES users(id), event text NOT NULL, payload jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT now());
