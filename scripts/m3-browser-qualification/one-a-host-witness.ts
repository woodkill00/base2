import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';

const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const CODES = new Set([
  'runtime_scope','workspace_identity','invalid_input','owner_detail','before_assignment',
  'before_colleague_detail','before_colleague_list','before_colleague_candidates',
  'after_colleague_detail','after_colleague_list','after_colleague_candidates',
  'after_owner_unassigned','history_changed','probe_runtime_error','private_protocol_invalid',
]);

type Spawn = () => ChildProcessWithoutNullStreams;

// This callback is provided by the trusted host runner, not the page or its
// environment. Its only permitted target is compose exec -T exact api-a-on
// service with a pinned inline Python witness and no role/secret overrides.
export function makePrivateWitness(start: Spawn, owner: string, colleague: string) {
  if (![owner, colleague].every(value => UUID.test(value)) || owner === colleague)
    throw Error('one_a_identity_refused');
  let state = 'fresh';
  let child: ChildProcessWithoutNullStreams | undefined;
  let completed: Promise<number | null> | undefined;
  let nextStatus: (() => void) | undefined;
  let buffer = Buffer.alloc(0);
  let messages: string[] = [];
  let fault = false;
  let total = 0;
  const wake = () => nextStatus?.();
  const open = () => {
    child = start();
    child.stderr.resume();
    child.stdin.on('error', () => { fault = true; wake(); });
    completed = new Promise(resolve => {
      child!.once('error', () => { fault = true; wake(); resolve(null); });
      child!.once('close', code => { wake(); resolve(code); });
    });
    child.stdout.on('data', (value: Buffer) => {
      total += value.length;
      if (total > 256) { fault = true; wake(); child?.kill(); return; }
      buffer = Buffer.concat([buffer,value]);
      while (buffer.includes(10)) {
        const i = buffer.indexOf(10);
        messages.push(buffer.subarray(0,i).toString('utf8'));
        buffer = buffer.subarray(i+1);
      }
      wake();
    });
  };
  async function wait<T>(action: Promise<T>): Promise<T> {
    let timer: NodeJS.Timeout | undefined;
    try {
      return await Promise.race([action,new Promise<never>((_, reject) => {
        timer=setTimeout(()=>reject(Error('one_a_private_bridge_timeout')), 12_000);
      })]);
    } finally { if (timer) clearTimeout(timer); }
  }
  async function one(phase: 'before' | 'after') {
    await wait(new Promise<void>((resolve) => {
      nextStatus = () => { if (fault || messages.length) resolve(); };
      nextStatus();
    }));
    nextStatus = undefined;
    const line = messages.shift();
    if (fault || typeof line !== 'string') throw Error('one_a_private_bridge_transport');
    const prefix = 'one-a-witness:' + phase + ':';
    if (line === prefix + 'passed') return;
    const code = line.startsWith(prefix + 'failed:') ? line.slice((prefix+'failed:').length) : '';
    if (!CODES.has(code)) throw Error('one_a_private_bridge_marker');
    throw Error('one_a_private_bridge_' + code);
  }
  return {
    async before(submission: string, assignee: string) {
      if (state !== 'fresh' || assignee !== colleague || submission === colleague ||
          submission === owner || !UUID.test(submission)) throw Error('one_a_private_bridge_before_subject');
      state = 'before_pending';
      open();
      child!.stdin.write(JSON.stringify({phase:'before',owner,colleague,submission})+'\n');
      await one('before');
      if (messages.length || buffer.length) throw Error('one_a_private_bridge_early_output');
      state = 'before_verified';
    },
    async after() {
      if (state !== 'before_verified') throw Error('one_a_private_bridge_phase');
      state = 'after_pending';
      child!.stdin.end('{"phase":"after"}\n');
      await one('after');
      if (await wait(completed!) !== 0 || messages.length || buffer.length || fault)
        throw Error('one_a_private_bridge_incomplete');
      state = 'done';
    },
    async close() {
      if (state === 'done' || state === 'fresh') return;
      child?.kill();
      if (completed) await wait(completed);
      state = 'closed';
    },
  };
}
