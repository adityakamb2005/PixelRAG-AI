import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { before, after, test } from 'node:test';
import { PGlite } from '@electric-sql/pglite';

// These are PostgreSQL policy/constraint tests, not Supabase Auth/Storage emulation.
const db = new PGlite();
const a = '00000000-0000-4000-8000-000000000001';
const b = '00000000-0000-4000-8000-000000000002';
const da = '10000000-0000-4000-8000-000000000001';
const dbb = '10000000-0000-4000-8000-000000000002';
const pa = '20000000-0000-4000-8000-000000000001';
const ca = '30000000-0000-4000-8000-000000000001';
const ma = '40000000-0000-4000-8000-000000000001';
const sha = 'a'.repeat(64);

async function asRole(role, owner, action) {
  await db.exec(`SET ROLE ${role}`);
  await db.query("SELECT set_config('request.jwt.claim.sub', $1, false)", [owner ?? '']);
  try { return await action(); } finally { await db.exec('RESET ROLE'); }
}

before(async () => {
  await db.exec(`
    CREATE ROLE anon NOLOGIN;
    CREATE ROLE authenticated NOLOGIN;
    CREATE ROLE service_role NOLOGIN BYPASSRLS;
    CREATE SCHEMA auth;
    CREATE TABLE auth.users(id uuid PRIMARY KEY);
    CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS
      $$ SELECT nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
    CREATE SCHEMA storage;
    CREATE TABLE storage.buckets(id text PRIMARY KEY, name text, public boolean,
      file_size_limit bigint, allowed_mime_types text[]);
    CREATE TABLE storage.objects(id uuid PRIMARY KEY DEFAULT gen_random_uuid(), bucket_id text, name text);
    ALTER TABLE storage.objects ENABLE ROW LEVEL SECURITY;
    GRANT USAGE ON SCHEMA public, auth, storage TO anon, authenticated, service_role;
    GRANT ALL ON storage.objects TO anon, authenticated, service_role;
  `);
  const migrationDir = new URL('../../infrastructure/migrations/', import.meta.url);
  for (const filename of (await readdir(migrationDir)).filter(name => name.endsWith('.sql')).sort())
    await db.exec(await readFile(new URL(filename, migrationDir), 'utf8'));
  await db.query('INSERT INTO auth.users(id) VALUES ($1), ($2)', [a, b]);
  for (const [id, owner] of [[da, a], [dbb, b]]) {
    await db.query(`INSERT INTO documents(id, owner_id, title, filename, byte_size, sha256, storage_path)
      VALUES ($1,$2,'AVL','notes.pdf',100,$3,$4)`, [id, owner, sha, `${owner}/${id}/original.pdf`]);
  }
  await db.query(`INSERT INTO document_pages(id, document_id, owner_id, page_number,
    image_path, width, height, image_sha256) VALUES ($1,$2,$3,1,$4,100,200,$5)`,
    [pa, da, a, `${a}/${da}/${pa}.png`, sha]);
  await db.query('INSERT INTO conversations(id, owner_id) VALUES ($1,$2)', [ca, a]);
  await db.query('INSERT INTO conversation_documents(conversation_id,document_id,owner_id) VALUES ($1,$2,$3)', [ca, da, a]);
  await db.query(`INSERT INTO messages(id,conversation_id,owner_id,role,status,content,answer_status)
    VALUES ($1,$2,$3,'assistant','completed','A grounded explanation','grounded')`, [ma, ca, a]);
});

after(async () => { await db.close(); });

test('operator queue snapshot excludes frozen ingest and refuses RLS-filtered results', async () => {
  const sql = await readFile(new URL('../../scripts/queue-health.sql', import.meta.url), 'utf8');
  const snapshot = async () => (await db.exec(sql)).flatMap(result => result.rows);
  const empty = {
    due_jobs: 0, oldest_due_seconds: null, delayed_jobs: 0, queued_retries: 0,
    leased_jobs: 0, expired_leases: 0, failed_jobs_24h: 0, frozen_ingest_jobs: 0,
    deleting_documents: 0, oldest_deleting_update_seconds: null,
  };
  assert.deepEqual(await snapshot(), [empty]);
  const inserted = [];
  try {
    const cases = [
      // status, seconds until eligible / lease expiry / finish, previous attempts
      ['queued', -90, 0], ['queued', 300, 1], ['rendering', 120, 1],
      ['indexing', -30, 3], ['failed', -60, 3], ['failed', -172800, 3],
      ['completed', -60, 1],
    ];
    for (const [i, [status, offset, attempt]] of cases.entries()) {
      const owner = i % 2 ? a : b;
      const { rows: [{ id }] } = await db.query('select gen_random_uuid() as id');
      const deleting = i === 1;
      await db.query(`insert into public.documents
        (id, owner_id, title, filename, byte_size, sha256, storage_path, status, updated_at)
        values ($1,$2,'Title fixture','filename fixture',1,$3,$4,$5,now() - interval '3 minutes')`,
        [id, owner, sha, `${owner}/${id}/original.pdf`, deleting ? 'deleting' : 'processing']);
      inserted.push(id);
      await db.query(`with t as (select now() + make_interval(secs => $6) as stamp)
        insert into public.processing_jobs
          (document_id, owner_id, kind, status, attempt, available_at, lease_token, lease_expires_at, finished_at)
        select $1, $2, $3, $4, $5, t.stamp,
          case when $4 in ('rendering','indexing') then gen_random_uuid() end,
          case when $4 in ('rendering','indexing') then t.stamp end,
          case when $4 in ('failed','completed') then t.stamp end from t`,
        [id, owner, deleting ? 'delete' : 'ingest', status, attempt, offset]);
    }
    const [snapshotRow] = await snapshot();
    const { oldest_due_seconds, oldest_deleting_update_seconds, ...counts } = snapshotRow;
    assert.deepEqual(counts, {
      due_jobs: 1, delayed_jobs: 1, queued_retries: 1, leased_jobs: 1,
      expired_leases: 1, failed_jobs_24h: 1, frozen_ingest_jobs: 0, deleting_documents: 1,
    });
    assert.ok(oldest_due_seconds >= 90 && oldest_due_seconds < 120);
    assert.ok(oldest_deleting_update_seconds >= 180 && oldest_deleting_update_seconds < 210);
    for (const owner of [a, b]) await db.query('select pixelrag_private.freeze_account($1)', [owner]);
    const [frozen] = await snapshot();
    assert.deepEqual(frozen, {
      ...empty, delayed_jobs: 1, queued_retries: 1, failed_jobs_24h: 1,
      frozen_ingest_jobs: 3, deleting_documents: 1,
      oldest_deleting_update_seconds: frozen.oldest_deleting_update_seconds,
    });
    assert.ok(frozen.oldest_deleting_update_seconds >= oldest_deleting_update_seconds);
    await asRole('authenticated', a, async () => {
      try { await assert.rejects(snapshot, error => error.code === '42501'); }
      finally { await db.exec('rollback'); }
    });
  } finally {
    await db.query('delete from pixelrag_private.account_write_gates where owner_id in ($1,$2)', [a,b]);
    for (const id of inserted) await db.query('delete from public.documents where id=$1', [id]);
  }
});

test('operator queue clock includes rows visible after the transaction opened', async () => {
  const sql = await readFile(new URL('../../scripts/queue-health.sql', import.meta.url), 'utf8');
  // Keep the SELECT under the earlier transaction clock to reproduce a row
  // with an update timestamp between transaction start and the SELECT snapshot.
  const query = sql.replace(/^begin read only;\r?$/m, '').replace(/^commit;\r?$/m, '');
  await db.exec('begin');
  try {
    await db.query('select pg_sleep(0.1)');
    const { rows: [{ id }] } = await db.query('select gen_random_uuid() as id');
    await db.query(`insert into public.documents
      (id, owner_id, title, filename, byte_size, sha256, storage_path, status, updated_at)
      values ($1,$2,'Queue clock fixture','clock.pdf',1,$3,$4,'deleting',clock_timestamp())`,
      [id, a, sha, `${a}/${id}/original.pdf`]);
    const [snapshot] = (await db.exec(query)).flatMap(result => result.rows);
    assert.equal(snapshot.deleting_documents, 1);
    assert.ok(snapshot.oldest_deleting_update_seconds >= 0, 'deletion age must be nonnegative');
  } finally {
    await db.exec('rollback');
  }
});

test('private Storage inventory counts references, reservations and ambiguous prefixes without exposing keys', async () => {
  const sql = await readFile(new URL('../../scripts/storage-inventory.sql', import.meta.url), 'utf8');
  const snapshot = async () => (await db.exec(sql)).flatMap(result => result.rows);
  assert.deepEqual(await snapshot(), []);
  const version = '70000000-0000-4000-8000-000000000001';
  const other = '70000000-0000-4000-8000-000000000002';
  const reserved = '70000000-0000-4000-8000-000000000003';
  const cases = [
    ['documents', `${a}/${da}/original.pdf`],
    ['documents', `${b}/${da}/original.pdf`], // Same document, wrong owner.
    ['documents', `${a}/${reserved}/original.pdf`],
    ['documents', `${b}/${reserved}/original.pdf`], // Another owner's reservation does not match.
    ['documents', 'malformed-owner/fixture/private-title.pdf'],
    ['documents', `${a}/${da}/original.pdf.extra`],
    ['page-images', `${a}/${da}/${pa}.png`],
    ['page-images', `${a}/${da}/${other}.png`], // Unpublished page shares the live prefix.
    ['retrieval-artifacts', `${b}/${dbb}/${version}/manifest.json`],
    ['retrieval-artifacts', `${b}/${dbb}/${version}/index.faiss`],
    ['retrieval-artifacts', `${b}/${dbb}/${other}/index.faiss`], // Other build version.
    ['unrelated', 'fixture'],
  ];
  const inserted = [];
  try {
    await db.query('update public.documents set index_version=$1 where id=$2', [version, dbb]);
    await db.query(`insert into public.idempotency_requests
      (owner_id, key, operation, request_sha256, status, response_status, resource_ids)
      values ($1,$2,'upload_document',$3,'failed',502,$4::jsonb)`,
      [a, reserved, sha, JSON.stringify({ document_id: reserved })]);
    for (const [bucket, name] of cases) {
      const { rows: [{ id }] } = await db.query(
        'insert into storage.objects(bucket_id,name) values ($1,$2) returning id', [bucket, name]);
      inserted.push(id);
    }
    const expected = [
      ['documents', 'owner_mismatch', 1], ['documents', 'referenced', 1],
      ['documents', 'unrecognized_key', 2], ['documents', 'untracked_prefix', 1],
      ['documents', 'upload_reservation', 1], ['page-images', 'document_prefix', 1],
      ['page-images', 'referenced', 1], ['retrieval-artifacts', 'document_prefix', 1],
      ['retrieval-artifacts', 'referenced', 2],
    ].map(([bucket_id, category, objects]) => ({ bucket_id, category, objects }));
    assert.deepEqual(await snapshot(), expected);
    await asRole('authenticated', a, async () => {
      try { await assert.rejects(snapshot, error => error.code === '42501'); }
      finally { await db.exec('rollback'); }
    });
    assert.deepEqual(await snapshot(), expected);
  } finally {
    for (const id of inserted) await db.query('delete from storage.objects where id=$1', [id]);
    await db.query('delete from public.idempotency_requests where owner_id=$1 and key=$2', [a, reserved]);
    await db.query('update public.documents set index_version=null where id=$1', [dbb]);
  }
});

test('restore gate rejects lost rows, incomplete page maps and missing owned or cited objects', async () => {
  const sql = await readFile(new URL('../../scripts/verify-restored-sources.sql', import.meta.url), 'utf8');
  async function rejected(pattern) {
    try { await assert.rejects(db.exec(sql), pattern); }
    finally { await db.exec('rollback'); }
  }
  const current = '70000000-0000-4000-8000-000000000011';
  const cited = '70000000-0000-4000-8000-000000000012';
  const prefix = `${a}/${da}/`;
  const keys = [['documents', 'original.pdf'], ['page-images', `${pa}.png`],
    ...[current, cited].flatMap(v => [['retrieval-artifacts', v + '/manifest.json'], ['retrieval-artifacts', v + '/index.faiss']])];
  const stored = [];
  try {
    await rejected(/retained count of ready documents/);
    await db.exec("SET pixelrag.expected_ready_documents = '1'");
    await rejected(/documents 0, incomplete page maps 0, missing objects 0/);
    await db.query(`UPDATE public.documents SET status='ready',page_count=2,index_version=$1,
      pipeline_fingerprint='fixture' WHERE id=$2`, [current, da]);
    await db.query(`INSERT INTO public.citations(message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
      VALUES ($1,$2,$3,$4,$5,1,1,$6)`, [ma, ca, a, da, pa, cited]);
    for (const [bucket, name] of keys) {
      const { rows: [{ id }] } = await db.query(
        'INSERT INTO storage.objects(bucket_id,name) VALUES ($1,$2) RETURNING id', [bucket, prefix + name]);
      stored.push(id);
    }
    await rejected(/documents 1, incomplete page maps 1, missing objects 0/);
    await db.query('UPDATE public.documents SET page_count=1 WHERE id=$1', [da]);
    await db.exec(sql);
    for (const [i, id] of stored.entries()) {
      // The same apparent object in a different owner's prefix cannot satisfy a reference.
      await db.query('UPDATE storage.objects SET name=$2 WHERE id=$1', [id, `${b}/${da}/${keys[i][1]}`]);
      await rejected(/documents 1, incomplete page maps 0, missing objects 1/);
      await db.query('UPDATE storage.objects SET name=$2 WHERE id=$1', [id, prefix + keys[i][1]]);
    }
    await asRole('authenticated', a, async () => {
      try { await assert.rejects(db.exec(sql), e => e.code === '42501'); }
      finally { await db.exec('rollback'); }
    });
    await db.exec(sql);
  } finally {
    for (const id of stored) await db.query('DELETE FROM storage.objects WHERE id=$1', [id]);
    await db.query('DELETE FROM public.citations WHERE message_id=$1 AND index_version=$2', [ma, cited]);
    await db.query("UPDATE public.documents SET status='upload_pending',page_count=null,index_version=null,pipeline_fingerprint=null WHERE id=$1", [da]);
    await db.exec('RESET pixelrag.expected_ready_documents');
  }
});

test('deployment verifier detects exposed buckets, excessive grants and disabled write gates', async () => {
  const sql = await readFile(new URL('../../scripts/verify-database.sql', import.meta.url), 'utf8');
  await db.exec(sql);
  await db.exec("UPDATE storage.buckets SET public=true WHERE id='documents'");
  try { await assert.rejects(db.exec(sql), /private buckets/); }
  finally { await db.exec("UPDATE storage.buckets SET public=false WHERE id='documents'"); }
  await db.exec('GRANT UPDATE ON public.documents TO authenticated');
  try { await assert.rejects(db.exec(sql), /privileges are too broad/); }
  finally { await db.exec('REVOKE UPDATE ON public.documents FROM authenticated'); }
  await db.exec('GRANT EXECUTE ON FUNCTION pixelrag_private.freeze_account(uuid) TO service_role');
  try { await assert.rejects(db.exec(sql), /write gate grants/); }
  finally { await db.exec('REVOKE EXECUTE ON FUNCTION pixelrag_private.freeze_account(uuid) FROM service_role'); }
  await db.exec('CREATE ROLE unreviewed_operator; GRANT EXECUTE ON FUNCTION pixelrag_private.freeze_account(uuid) TO unreviewed_operator');
  try { await assert.rejects(db.exec(sql), /write gate function security/); }
  finally { await db.exec('REVOKE EXECUTE ON FUNCTION pixelrag_private.freeze_account(uuid) FROM unreviewed_operator; DROP ROLE unreviewed_operator'); }
  await db.exec('ALTER FUNCTION pixelrag_private.admit_write(uuid) SET search_path TO public');
  try { await assert.rejects(db.exec(sql), /write gate function security/); }
  finally { await db.exec("ALTER FUNCTION pixelrag_private.admit_write(uuid) SET search_path TO ''"); }
  await db.exec('ALTER FUNCTION pixelrag_private.require_writable_owner() SECURITY INVOKER');
  try { await assert.rejects(db.exec(sql), /write gate function security/); }
  finally { await db.exec('ALTER FUNCTION pixelrag_private.require_writable_owner() SECURITY DEFINER'); }
  await db.exec('ALTER TABLE public.processing_jobs DISABLE TRIGGER account_progress');
  try { await assert.rejects(db.exec(sql), /write gate is incomplete/); }
  finally { await db.exec('ALTER TABLE public.processing_jobs ENABLE TRIGGER account_progress'); }
});

test('migration executes and creates all eight owner-scoped RLS tables', async () => {
  const { rows } = await db.query(`SELECT relname, relrowsecurity FROM pg_class
    WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' ORDER BY relname`);
  assert.equal(rows.length, 8);
  assert.ok(rows.every(row => row.relrowsecurity));
});

test('authenticated SELECT filters to verified owner claim, anonymous reads fail', async () => {
  await asRole('authenticated', a, async () => {
    const { rows } = await db.query('SELECT id FROM documents');
    assert.deepEqual(rows.map(row => row.id), [da]);
    assert.equal((await db.query('SELECT id FROM documents WHERE id=$1', [dbb])).rows.length, 0);
  });
  await asRole('authenticated', b, async () => {
    assert.equal((await db.query('SELECT id FROM document_pages')).rows.length, 0);
    assert.equal((await db.query('SELECT id FROM conversations')).rows.length, 0);
    assert.equal((await db.query('SELECT id FROM messages')).rows.length, 0);
  });
  await asRole('authenticated', null, async () => {
    assert.equal((await db.query('SELECT id FROM documents')).rows.length, 0);
  });
  await asRole('anon', null, () => assert.rejects(db.query('SELECT * FROM documents'), /permission denied/));
});

test('authenticated direct writes and internal idempotency reads are denied', async () => {
  await asRole('authenticated', a, async () => {
    await assert.rejects(db.query("UPDATE documents SET title='hijacked' WHERE id=$1", [da]), /permission denied/);
    await assert.rejects(db.query('DELETE FROM documents WHERE id=$1', [da]), /permission denied/);
    await assert.rejects(db.query('SELECT * FROM idempotency_requests'), /permission denied/);
  });
});

test('page cannot claim a different document owner', async () => {
  const badPage = '20000000-0000-4000-8000-000000000003';
  await assert.rejects(db.query(`INSERT INTO document_pages(id,document_id,owner_id,page_number,image_path,width,height,image_sha256)
    VALUES ($1,$2,$3,2,$4,100,100,$5)`, [badPage, da, b, `${b}/${da}/${badPage}.png`, sha]), /foreign key constraint/);
});

test('conversation membership rejects another owner document', async () => {
  await assert.rejects(db.query('INSERT INTO conversation_documents(conversation_id,document_id,owner_id) VALUES ($1,$2,$3)',
    [ca, dbb, a]), /foreign key constraint/);
});

test('page identity is immutable and one-based', async () => {
  await assert.rejects(db.query('UPDATE document_pages SET page_number=2 WHERE id=$1', [pa]), /immutable/);
  const invalid = '20000000-0000-4000-8000-000000000004';
  await assert.rejects(db.query(`INSERT INTO document_pages(id,document_id,owner_id,page_number,image_path,width,height,image_sha256)
    VALUES ($1,$2,$3,0,$4,100,100,$5)`, [invalid, da, a, `${a}/${da}/${invalid}.png`, sha]), /check constraint/);
});

test('ready document requires complete index metadata', async () => {
  await assert.rejects(db.query("UPDATE documents SET status='ready' WHERE id=$1", [da]), /check constraint/);
});

test('runtime guard permits only one pending assistant per conversation', async () => {
  const first = '40000000-0000-4000-8000-000000000007';
  const second = '40000000-0000-4000-8000-000000000008';
  const sql = `INSERT INTO messages(id,conversation_id,owner_id,role,status) VALUES ($1,$2,$3,'assistant','pending')`;
  await db.query(sql, [first, ca, a]);
  try { await assert.rejects(db.query(sql, [second, ca, a]), /unique constraint/); }
  finally { await db.query('DELETE FROM messages WHERE id=$1', [first]); }
});

test('atomic enqueue is service-only, owner-scoped, and duplicate active work is rejected', async () => {
  await asRole('authenticated', a, () => assert.rejects(db.query('SELECT enqueue_document($1,$2)', [da, a]), /permission denied/));
  await asRole('service_role', null, async () => {
    await assert.rejects(db.query('SELECT enqueue_document($1,$2)', [da, b]), /not found/);
    await db.query('SELECT enqueue_document($1,$2)', [da, a]);
    assert.equal((await db.query('SELECT status FROM documents WHERE id=$1', [da])).rows[0].status, 'queued');
    await assert.rejects(db.query('SELECT enqueue_document($1,$2)', [da, a]), /current state/);
    await assert.rejects(db.query('INSERT INTO processing_jobs(document_id,owner_id) VALUES ($1,$2)', [da, a]), /unique constraint/);
  });
});

test('enqueue rolls back inserted job when document state update fails', async () => {
  const id = '10000000-0000-4000-8000-000000000003';
  await db.query(`INSERT INTO documents(id,owner_id,title,filename,byte_size,sha256,storage_path)
    VALUES ($1,$2,'Rollback','notes.pdf',100,$3,$4)`, [id, a, sha, `${a}/${id}/original.pdf`]);
  await db.exec(`CREATE FUNCTION public.test_only_fail_enqueue() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'Forced document update failure'; END; $$;
    CREATE TRIGGER test_only_fail_enqueue BEFORE UPDATE ON documents
      FOR EACH ROW WHEN (NEW.id='${id}'::uuid AND NEW.status='queued')
      EXECUTE FUNCTION public.test_only_fail_enqueue();`);
  try {
    await asRole('service_role', null, () =>
      assert.rejects(db.query('SELECT enqueue_document($1,$2)', [id, a]), /Forced document update failure/));
    assert.equal((await db.query('SELECT status FROM documents WHERE id=$1', [id])).rows[0].status, 'upload_pending');
    assert.equal((await db.query('SELECT * FROM processing_jobs WHERE document_id=$1', [id])).rows.length, 0);
  } finally {
    await db.exec('DROP TRIGGER test_only_fail_enqueue ON documents; DROP FUNCTION public.test_only_fail_enqueue();');
    await db.query('DELETE FROM documents WHERE id=$1', [id]);
  }
});

test('processing stage requires lease, and attempts are bounded', async () => {
  await assert.rejects(db.query("UPDATE processing_jobs SET status='rendering' WHERE document_id=$1", [da]), /check constraint/);
  await assert.rejects(db.query('UPDATE processing_jobs SET attempt=4 WHERE document_id=$1', [da]), /check constraint/);
});

test('citations accept only assistant messages, same-owner pages and conversation scope', async () => {
  await db.query(`INSERT INTO citations(message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
    VALUES ($1,$2,$3,$4,$5,1,0.9,$6)`, [ma, ca, a, da, pa, '50000000-0000-4000-8000-000000000001']);
  const userMessage = '40000000-0000-4000-8000-000000000002';
  await db.query(`INSERT INTO messages(id,conversation_id,owner_id,role,status,content)
    VALUES ($1,$2,$3,'user','completed','Question')`, [userMessage, ca, a]);
  await assert.rejects(db.query(`INSERT INTO citations(message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
    VALUES ($1,$2,$3,$4,$5,1,0.9,$6)`, [userMessage, ca, a, da, pa, '50000000-0000-4000-8000-000000000001']), /foreign key constraint/);

  // A valid same-owner page is still forbidden when its document is outside this conversation.
  const outsideDoc = '10000000-0000-4000-8000-000000000004';
  const outsidePage = '20000000-0000-4000-8000-000000000005';
  const foreignPage = '20000000-0000-4000-8000-000000000006';
  await db.query(`INSERT INTO documents(id,owner_id,title,filename,byte_size,sha256,storage_path)
    VALUES ($1,$2,'Outside scope','notes.pdf',100,$3,$4)`, [outsideDoc, a, sha, `${a}/${outsideDoc}/original.pdf`]);
  for (const [page, doc, owner] of [[outsidePage, outsideDoc, a], [foreignPage, dbb, b]]) {
    await db.query(`INSERT INTO document_pages(id,document_id,owner_id,page_number,image_path,width,height,image_sha256)
      VALUES ($1,$2,$3,1,$4,100,100,$5)`, [page, doc, owner, `${owner}/${doc}/${page}.png`, sha]);
  }
  await assert.rejects(db.query(`INSERT INTO citations(message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
    VALUES ($1,$2,$3,$4,$5,2,0.9,$6)`, [ma, ca, a, outsideDoc, outsidePage, '50000000-0000-4000-8000-000000000001']), /foreign key constraint/);
  // Keep authorized document and assistant scope while substituting another owner's page.
  await assert.rejects(db.query(`INSERT INTO citations(message_id,conversation_id,owner_id,document_id,page_id,label,score,index_version)
    VALUES ($1,$2,$3,$4,$5,2,0.9,$6)`, [ma, ca, a, da, foreignPage, '50000000-0000-4000-8000-000000000001']), /foreign key constraint/);
  await asRole('authenticated', b, async () => assert.equal((await db.query('SELECT * FROM citations')).rows.length, 0));
});

test('private storage restrictive policy survives permissive policies elsewhere', async () => {
  const { rows } = await db.query('SELECT id, public FROM storage.buckets ORDER BY id');
  assert.equal(rows.length, 3);
  assert.ok(rows.every(row => row.public === false));
  await db.exec(`CREATE POLICY test_only_permissive ON storage.objects FOR ALL TO anon, authenticated USING (true) WITH CHECK (true);
    INSERT INTO storage.objects(bucket_id) VALUES ('documents'),('page-images'),('retrieval-artifacts'),('unrelated');`);
  for (const role of ['anon', 'authenticated']) {
    await asRole(role, a, async () => {
      assert.deepEqual((await db.query('SELECT bucket_id FROM storage.objects')).rows, [{ bucket_id: 'unrelated' }]);
      await assert.rejects(db.query("INSERT INTO storage.objects(bucket_id) VALUES ('documents')"), /row-level security policy/);
    });
  }
});

test('idempotency keys are unique by owner and operation', async () => {
  const key = '60000000-0000-4000-8000-000000000001';
  await db.query(`INSERT INTO idempotency_requests(owner_id,key,operation,request_sha256)
    VALUES ($1,$2,'upload_document',$3)`, [a, key, sha]);
  await assert.rejects(db.query(`INSERT INTO idempotency_requests(owner_id,key,operation,request_sha256)
    VALUES ($1,$2,'upload_document',$3)`, [a, key, sha]), /unique constraint/);
  await db.query(`INSERT INTO idempotency_requests(owner_id,key,operation,request_sha256)
    VALUES ($1,$2,'upload_document',$3)`, [b, key, sha]);
});

test('hard source deletion invalidates fixed conversation scope and removes stale citations', async () => {
  await db.query('DELETE FROM documents WHERE id=$1', [da]);
  assert.ok((await db.query('SELECT scope_invalidated_at FROM conversations WHERE id=$1', [ca])).rows[0].scope_invalidated_at);
  assert.equal((await db.query('SELECT * FROM conversation_documents WHERE conversation_id=$1', [ca])).rows.length, 0);
  assert.equal((await db.query('SELECT * FROM citations WHERE message_id=$1', [ma])).rows.length, 0);
  assert.equal((await db.query('SELECT * FROM messages WHERE id=$1', [ma])).rows.length, 1);
});
