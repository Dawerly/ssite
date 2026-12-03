PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
 name TEXT NOT NULL, password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','viewer')),
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS units (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE COLLATE NOCASE,
 city TEXT NOT NULL, address TEXT NOT NULL, description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS models (
 id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES categories(id),
 brand TEXT NOT NULL, name TEXT NOT NULL, type TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '', photo TEXT NOT NULL DEFAULT '',
 UNIQUE(category_id,brand,name)
);
CREATE TABLE IF NOT EXISTS equipment (
 id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE COLLATE NOCASE,
 vin TEXT NOT NULL UNIQUE COLLATE NOCASE,
 unit_id INTEGER NOT NULL REFERENCES units(id), model_id INTEGER NOT NULL REFERENCES models(id),
 year INTEGER NOT NULL CHECK(year BETWEEN 1900 AND 2100), mileage INTEGER NOT NULL CHECK(mileage >= 0),
 condition TEXT NOT NULL CHECK(condition IN ('Справна','Пошкоджена')),
 location TEXT NOT NULL CHECK(location IN ('У частині','На позиції','У дорозі до частини','У дорозі до позиції','У ремонті')),
 destination TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', photo TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS history (
 id INTEGER PRIMARY KEY, equipment_id INTEGER NOT NULL REFERENCES equipment(id),
 user_id INTEGER NOT NULL REFERENCES users(id), details TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS equipment_unit_model ON equipment(unit_id,model_id);

CREATE TABLE IF NOT EXISTS unit_categories (
 unit_id INTEGER NOT NULL REFERENCES units(id),
 category_id INTEGER NOT NULL REFERENCES categories(id),
 PRIMARY KEY(unit_id,category_id)
);
CREATE TABLE IF NOT EXISTS unit_models (
 unit_id INTEGER NOT NULL REFERENCES units(id),
 model_id INTEGER NOT NULL REFERENCES models(id),
 PRIMARY KEY(unit_id,model_id)
);

CREATE INDEX IF NOT EXISTS equipment_model ON equipment(model_id);
CREATE INDEX IF NOT EXISTS history_equipment ON history(equipment_id);
CREATE INDEX IF NOT EXISTS unit_models_model ON unit_models(model_id);
