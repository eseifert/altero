/**
 * Start a real server on a throwaway database and fill it with a demo library.
 *
 * Unlike `e2e/setup.ts`, whose fixtures are shaped to break things, this one
 * is shaped to be looked at: well-known publications, nested collections,
 * colored tags, a reading note, a PDF and a group with members. Everything
 * arrives through the CLI and the v3 API, as on a real instance synced from
 * Zotero Desktop. The accounts are fictional.
 */
import { type ChildProcess, execFileSync, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdtempSync, openSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

import { recordDigest, syncReferences } from './references'
import { DEMO, PASSWORD, PORT, STATE_FILE, type State, USERNAME } from './state'

const ROOT = resolve(import.meta.dirname, '..', '..')
const BASE = `http://127.0.0.1:${PORT}`

function command(name: string): [string, string[]] {
  const local = join(ROOT, '.venv', 'bin', name)
  return existsSync(local) ? [local, []] : ['uv', ['run', name]]
}

function run(name: string, args: string[], env: NodeJS.ProcessEnv, input?: string): string {
  const [program, prefix] = command(name)
  return execFileSync(program, [...prefix, ...args], { cwd: ROOT, env, input, encoding: 'utf8', stdio: 'pipe' })
}

async function waitFor(url: string): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      if ((await fetch(url)).ok) return
    } catch {
      // Not listening yet.
    }
    await new Promise((done) => setTimeout(done, 200))
  }
  throw new Error(`The server did not answer at ${url}`)
}

type Call = (path: string, init?: RequestInit) => Promise<Response>

function api(key: string): Call {
  return async (path, init = {}) => {
    const response = await fetch(`${BASE}${path}`, {
      ...init,
        headers: { 'Zotero-API-Key': key, ...(init.headers ?? {}) },
    })
    if (!response.ok) throw new Error(`${init.method ?? 'GET'} ${path}: ${response.status} ${await response.text()}`)
    return response
  }
}

/**
 * Fixed, distinct timestamps, as a desktop sends its own: the list order and
 * every date on screen are then the same on each run, so an unchanged screen
 * captures to the same bytes and only real changes show in a diff.
 */
let clock = Date.parse('2026-03-02T09:00:00Z')
function stamped(object: unknown): unknown {
  clock += 7 * 60_000
  const date = new Date(clock).toISOString().replace('.000', '')
  return { dateAdded: date, dateModified: date, ...(object as object) }
}

async function post(call: Call, path: string, objects: unknown[]): Promise<string[]> {
  if (path.endsWith('/items')) objects = objects.map(stamped)
  const response = await call(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(objects),
  })
  const body = (await response.json()) as {
    successful: Record<string, { key: string }>
    failed: Record<string, unknown>
  }
  if (Object.keys(body.failed).length) throw new Error(`${path}: ${JSON.stringify(body.failed)}`)
  return objects.map((_, index) => body.successful[String(index)]!.key)
}

/** A one-page PDF saying `text`, with a correct cross-reference table. */
function pdf(text: string): Buffer {
  const stream = `BT /F1 24 Tf 72 720 Td (${text}) Tj ET`
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
  ]
  let body = '%PDF-1.4\n'
  const offsets: number[] = []
  objects.forEach((object, index) => {
    offsets.push(body.length)
    body += `${index + 1} 0 obj\n${object}\nendobj\n`
  })
  const xref = body.length
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`
  body += offsets.map((offset) => `${String(offset).padStart(10, '0')} 00000 n \n`).join('')
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`
  return Buffer.from(body, 'latin1')
}

/** The desktop client's three-step upload. */
async function attach(call: Call, library: string, key: string, bytes: Buffer, filename: string, type: string) {
  const form = { 'If-None-Match': '*', 'Content-Type': 'application/x-www-form-urlencoded' }
  const authorized = (await (
    await call(`${library}/items/${key}/file`, {
      method: 'POST',
      headers: form,
      body: new URLSearchParams({
        md5: createHash('md5').update(bytes).digest('hex'),
        filename,
        filesize: String(bytes.length),
        mtime: '1700000000000',
        contentType: type,
      }),
    })
  ).json()) as { url: string; uploadKey: string }
  await fetch(authorized.url, { method: 'POST', body: new Uint8Array(bytes) })
  await call(`${library}/items/${key}/file`, {
    method: 'POST',
    headers: form,
    body: new URLSearchParams({ upload: authorized.uploadKey }),
  })
}

const author = (firstName: string, lastName: string) => ({ creatorType: 'author', firstName, lastName })
const tags = (...names: string[]) => names.map((tag) => ({ tag }))

async function seedLibrary(call: Call): Promise<Pick<State, 'collection' | 'item'>> {
  const mine = '/users/1'
  const [computing, information, biology, thesis] = await post(call, `${mine}/collections`, [
    { name: 'Computing' },
    { name: 'Information Theory' },
    { name: 'Molecular Biology' },
    { name: 'Thesis' },
  ])
  const [languages, intelligence] = await post(call, `${mine}/collections`, [
    { name: 'Programming', parentCollection: computing },
    { name: 'Intelligence', parentCollection: computing },
  ])
  await post(call, `${mine}/collections`, [
    { name: 'Chapter 1', parentCollection: thesis },
    { name: 'Chapter 2', parentCollection: thesis },
  ])

  const article = (fields: Record<string, unknown>) => ({ itemType: 'journalArticle', ...fields })
  const [shannon, , turing1936] = await post(call, `${mine}/items`, [
    article({
      title: 'A Mathematical Theory of Communication',
      creators: [author('Claude E.', 'Shannon')],
      publicationTitle: 'Bell System Technical Journal',
      volume: '27', issue: '3', pages: '379–423', date: '1948-07',
      DOI: '10.1002/j.1538-7305.1948.tb01338.x',
      language: 'en',
      abstractNote:
        'Develops a general theory of communication: a source, a noisy channel and a receiver, '
        + 'with entropy as the measure of information and the channel capacity as the limit on '
        + 'reliable transmission.',
      tags: tags('entropy', 'channel capacity', 'key paper'),
      collections: [information],
    }),
    article({
      title: 'Error Detecting and Error Correcting Codes',
      creators: [author('Richard W.', 'Hamming')],
      publicationTitle: 'Bell System Technical Journal',
      volume: '29', issue: '2', pages: '147–160', date: '1950-04',
      DOI: '10.1002/j.1538-7305.1950.tb00463.x',
      tags: tags('coding theory'),
      collections: [information],
    }),
    article({
      title: 'On Computable Numbers, with an Application to the Entscheidungsproblem',
      creators: [author('Alan M.', 'Turing')],
      publicationTitle: 'Proceedings of the London Mathematical Society',
      volume: 's2-42', issue: '1', pages: '230–265', date: '1937',
      DOI: '10.1112/plms/s2-42.1.230',
      tags: tags('computability', 'key paper'),
      collections: [computing],
    }),
    article({
      title: 'Computing Machinery and Intelligence',
      creators: [author('Alan M.', 'Turing')],
      publicationTitle: 'Mind',
      volume: 'LIX', issue: '236', pages: '433–460', date: '1950-10',
      DOI: '10.1093/mind/LIX.236.433',
      tags: tags('artificial intelligence', 'to read'),
      collections: [intelligence],
    }),
    article({
      title: 'Recursive Functions of Symbolic Expressions and Their Computation by Machine, Part I',
      creators: [author('John', 'McCarthy')],
      publicationTitle: 'Communications of the ACM',
      volume: '3', issue: '4', pages: '184–195', date: '1960-04',
      DOI: '10.1145/367177.367199',
      tags: tags('Lisp'),
      collections: [languages],
    }),
    article({
      title: 'Go To Statement Considered Harmful',
      creators: [author('Edsger W.', 'Dijkstra')],
      publicationTitle: 'Communications of the ACM',
      volume: '11', issue: '3', pages: '147–148', date: '1968-03',
      DOI: '10.1145/362929.362947',
      tags: tags('structured programming'),
      collections: [languages],
    }),
    article({
      title: 'An Axiomatic Basis for Computer Programming',
      creators: [author('C. A. R.', 'Hoare')],
      publicationTitle: 'Communications of the ACM',
      volume: '12', issue: '10', pages: '576–580', date: '1969-10',
      DOI: '10.1145/363235.363259',
      tags: tags('verification', 'to read'),
      collections: [languages, thesis],
    }),
    article({
      title: 'Programming with Abstract Data Types',
      creators: [author('Barbara', 'Liskov'), author('Stephen', 'Zilles')],
      publicationTitle: 'ACM SIGPLAN Notices',
      volume: '9', issue: '4', pages: '50–59', date: '1974-04',
      DOI: '10.1145/942572.807045',
      tags: tags('abstraction'),
      collections: [languages],
    }),
    article({
      title: 'Molecular Structure of Nucleic Acids: A Structure for Deoxyribose Nucleic Acid',
      creators: [author('James D.', 'Watson'), author('Francis H. C.', 'Crick')],
      publicationTitle: 'Nature',
      volume: '171', pages: '737–738', date: '1953-04-25',
      DOI: '10.1038/171737a0',
      tags: tags('DNA', 'key paper'),
      collections: [biology],
    }),
    article({
      title: 'Molecular Configuration in Sodium Thymonucleate',
      creators: [author('Rosalind E.', 'Franklin'), author('R. G.', 'Gosling')],
      publicationTitle: 'Nature',
      volume: '171', pages: '740–741', date: '1953-04-25',
      DOI: '10.1038/171740a0',
      tags: tags('DNA', 'X-ray diffraction'),
      collections: [biology],
    }),
    article({
      title: 'Invariante Variationsprobleme',
      creators: [author('Emmy', 'Noether')],
      publicationTitle: 'Nachrichten von der Gesellschaft der Wissenschaften zu Göttingen',
      pages: '235–257', date: '1918', language: 'de',
      tags: tags('symmetry'),
      collections: [thesis],
    }),
    {
      itemType: 'book',
      title: 'On the Origin of Species',
      creators: [author('Charles', 'Darwin')],
      publisher: 'John Murray', place: 'London', date: '1859',
      tags: tags('evolution'),
    },
    {
      itemType: 'book',
      title: 'The Art of Computer Programming, Volume 1: Fundamental Algorithms',
      creators: [author('Donald E.', 'Knuth')],
      publisher: 'Addison-Wesley', place: 'Reading, MA', date: '1968',
      tags: tags('algorithms'),
      collections: [computing],
    },
    {
      itemType: 'report',
      title: 'First Draft of a Report on the EDVAC',
      creators: [author('John', 'von Neumann')],
      institution: 'Moore School of Electrical Engineering, University of Pennsylvania',
      date: '1945-06-30',
      tags: tags('computer architecture'),
      collections: [computing],
    },
    {
      itemType: 'thesis',
      title: 'Recherches sur les substances radioactives',
      creators: [author('Marie', 'Curie')],
      university: 'Faculté des sciences de Paris', place: 'Paris', date: '1903',
      thesisType: 'Doctoral thesis', language: 'fr',
      tags: tags('radioactivity'),
    },
    {
      itemType: 'bookSection',
      title: 'Sketch of the Analytical Engine Invented by Charles Babbage, with Notes by the Translator',
      creators: [
        author('Luigi Federico', 'Menabrea'),
        { creatorType: 'translator', firstName: 'Ada', lastName: 'Lovelace' },
      ],
      bookTitle: 'Scientific Memoirs', volume: '3', pages: '666–731', date: '1843',
      publisher: 'Richard and John E. Taylor', place: 'London',
      tags: tags('computing history'),
      collections: [computing],
    },
  ])

  const [, pdfAttachment] = await post(call, `${mine}/items`, [
    {
      itemType: 'note',
      parentItem: shannon,
      note:
        '<h1>Reading notes</h1>'
        + '<p>Information is measured by <strong>entropy</strong>, the average uncertainty of a source:</p>'
        + '<ul><li>a fair coin carries one bit per toss;</li>'
        + '<li>redundancy is what makes error correction possible;</li>'
        + '<li>below the <em>channel capacity</em>, the error rate can be made arbitrarily small.</li></ul>'
        + '<blockquote><p>Compare with Hamming (1950) for a constructive code.</p></blockquote>',
    },
    {
      itemType: 'attachment',
      linkMode: 'imported_file',
      parentItem: shannon,
      title: 'Full Text PDF',
      contentType: 'application/pdf',
      filename: 'Shannon - 1948 - A Mathematical Theory of Communication.pdf',
    },
    {
      itemType: 'attachment',
      linkMode: 'linked_url',
      parentItem: turing1936,
      title: 'Publisher page',
      url: 'https://doi.org/10.1112/plms/s2-42.1.230',
    },
  ])
  await attach(
    call, mine, pdfAttachment!, pdf('A Mathematical Theory of Communication'),
    'Shannon - 1948 - A Mathematical Theory of Communication.pdf', 'application/pdf',
  )

  // As the desktop syncs them: the first few with a number key.
  await call(`${mine}/settings/tagColors`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      value: [
        { name: 'key paper', color: '#FF8C19' },
        { name: 'to read', color: '#2EA8E5' },
        { name: 'DNA', color: '#5FB236' },
      ],
    }),
  })

  return { collection: information!, item: shannon! }
}

async function seedGroup(call: Call, group: number): Promise<void> {
  const library = `/groups/${group}`
  const [reading] = await post(call, `${library}/collections`, [{ name: 'Seminar readings' }])
  await post(call, `${library}/items`, [
    {
      itemType: 'journalArticle',
      title: 'The Structure of Scientific Revolutions',
      creators: [author('Thomas S.', 'Kuhn')],
      date: '1962',
      collections: [reading],
    },
    {
      itemType: 'journalArticle',
      title: 'As We May Think',
      creators: [author('Vannevar', 'Bush')],
      publicationTitle: 'The Atlantic Monthly', date: '1945-07',
      collections: [reading],
    },
  ])
}

export default async function setup(): Promise<() => void> {
  if (!existsSync(join(ROOT, 'src', 'altero', 'web', 'static', 'index.html'))) {
    throw new Error('Build the interface first: npm run build')
  }
  const started = Date.now()

  const directory = mkdtempSync(join(tmpdir(), 'altero-screenshots-'))
  const env = {
    ...process.env,
    ALTERO_DATABASE_URL: `sqlite+aiosqlite:///${join(directory, 'altero.sqlite')}`,
    ALTERO_STORAGE_PATH: join(directory, 'storage'),
    ALTERO_PORT: PORT,
    ALTERO_PUBLIC_URL: BASE,
  }

  run('alembic', ['upgrade', 'head'], env)
  for (const [username, name] of DEMO) {
    run('altero', ['user', 'add', username, '--display-name', name], env)
  }
  run('altero', ['user', 'password', USERNAME], env, `${PASSWORD}\n${PASSWORD}\n`)
  run('altero', ['user', 'admin', USERNAME], env)
  const created = run('altero', ['group', 'add', 'History of Science Reading Group', '--owner', USERNAME], env)
  const group = /with id (\d+)/.exec(created)?.[1]
  if (!group) throw new Error('No group id was printed')
  run('altero', ['group', 'member', group, DEMO[1]![0], '--role', 'admin'], env)
  run('altero', ['group', 'member', group, DEMO[2]![0]], env)
  run('altero', ['group', 'member', group, DEMO[3]![0], '--permission', 'read'], env)
  // Seeding uses a key of its own, revoked afterwards, so the one on the
  // API keys screen has no minute-by-minute "last used" to change each run.
  const key = /Key for \S+: (\S+)/.exec(run('altero', ['key', 'add', USERNAME, '--groups', '--name', 'Seeding'], env))?.[1]
  if (!key) throw new Error('No API key was printed')

  const [program, prefix] = command('altero')
  const output = openSync(join(directory, 'server.log'), 'a')
  const server: ChildProcess = spawn(program, [...prefix, 'serve'], { cwd: ROOT, env, stdio: ['ignore', output, output] })
  await waitFor(`${BASE}/health`)

  const call = api(key)
  const seeded = await seedLibrary(call)
  await seedGroup(call, Number(group))

  run('altero', ['key', 'revoke', key], env)
  run('altero', ['key', 'add', USERNAME, '--groups', '--name', 'Zotero Desktop'], env)

  const state: State = { baseURL: BASE, group: Number(group), ...seeded }
  writeFileSync(STATE_FILE, JSON.stringify(state))

  return () => {
    server.kill()
    rmSync(directory, { recursive: true, force: true })
    rmSync(STATE_FILE, { force: true })
    syncReferences()
    recordDigest(started)
  }
}
