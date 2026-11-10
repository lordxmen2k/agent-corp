/**
 * LumiGreet - database access.
 *
 * One thin wrapper over `pg` so that every query in the app goes through the
 * same place, and one migration runner so that the api, the worker and the
 * scheduler always see the same schema.
 *
 * Nothing here logs a query parameter: post bodies and invite tokens must
 * never reach a log line.
 */

import { Pool, type PoolClient, type QueryResultRow } from 'pg';
import { readdir, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import type { AppConfig } from './config.js';

/** Anything that can run a query - a pool or a transaction client. */
export interface Queryable {
  query<T extends QueryResultRow = QueryResultRow>(
    text: string,
    params?: unknown[],
  ): Promise<{ rows: T[]; rowCount: number | null }>;
}

export class Database implements Queryable {
  readonly pool: Pool;

  constructor(config: AppConfig) {
    this.pool = new Pool({
      connectionString: config.databaseUrl,
      max: config.databasePoolMax,
      ssl: config.databaseSsl ? { rejectUnauthorized: false } : undefined,
      application_name: 'lumigreet',
      idleTimeoutMillis: 30_000,
    });
  }

  async query<T extends QueryResultRow = QueryResultRow>(
    text: string,
    params: unknown[] = [],
  ): Promise<T[]> {
    const result = await this.pool.query<T>(text, params as never[]);
    return result.rows;
  }

  async one<T extends QueryResultRow = QueryResultRow>(
    text: string,
    params: unknown[] = [],
  ): Promise<T | null> {
    const rows = await this.query<T>(text, params);
    return rows[0] ?? null;
  }

  /** Run `fn` inside a single transaction. The callback must use the client. */
  async transaction<T>(fn: (client: PoolClient) => Promise<T>): Promise<T> {
    const client = await this.pool.connect();
    try {
      await client.query('BEGIN');
      const value = await fn(client);
      await client.query('COMMIT');
      return value;
    } catch (error) {
      try {
        await client.query('ROLLBACK');
      } catch {
        /* the connection is already broken; the pool will discard it */
      }
      throw error;
    } finally {
      client.release();
    }
  }

  async healthy(): Promise<boolean> {
    try {
      await this.pool.query('SELECT 1');
      return true;
    } catch {
      return false;
    }
  }

  async close(): Promise<void> {
    await this.pool.end();
  }
}

/**
 * Apply every `*.sql` file in `migrationsDir` that has not been applied yet.
 *
 * Each file runs inside its own transaction together with the bookkeeping
 * row, so a failed migration never leaves a half-applied schema behind.
 */
export async function runMigrations(
  db: Database,
  migrationsDir: string,
): Promise<string[]> {
  await db.query(
    `CREATE TABLE IF NOT EXISTS schema_migrations (
       name text PRIMARY KEY,
       applied_at timestamptz NOT NULL DEFAULT now()
     )`,
  );

  const files = (await readdir(migrationsDir))
    .filter((name) => name.endsWith('.sql'))
    .sort();

  const applied = new Set(
    (await db.query<{ name: string }>('SELECT name FROM schema_migrations')).map(
      (row) => row.name,
    ),
  );

  const justApplied: string[] = [];

  for (const file of files) {
    if (applied.has(file)) continue;
    const sql = await readFile(join(migrationsDir, file), 'utf8');
    await db.transaction(async (client) => {
      await client.query(sql);
      await client.query('INSERT INTO schema_migrations (name) VALUES ($1)', [file]);
    });
    justApplied.push(file);
  }

  return justApplied;
}

/* -------------------------------------------------------------- CLI entry */

const invokedDirectly =
  typeof process.argv[1] === 'string' &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (invokedDirectly) {
  const { loadConfig } = await import('./config.js');
  const config = loadConfig();
  const db = new Database(config);
  try {
    const applied = await runMigrations(db, config.migrationsDir);
    // Only file names are printed - never a statement, never a value.
    console.log(
      applied.length > 0
        ? `migrations applied: ${applied.join(', ')}`
        : 'migrations already up to date',
    );
  } catch (error) {
    console.error('migration failed:', (error as Error).message);
    process.exitCode = 1;
  } finally {
    await db.close();
  }
}
