// JSON-lines transport only: no Pi coding-agent loop, tools, or system prompts.
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import {createModels, InMemoryCredentialStore} from '@earendil-works/pi-ai';
import {openaiCodexProvider} from '@earendil-works/pi-ai/providers/openai-codex';
import {configurePayload, routeForArguments} from './routing.mjs';

const PROVIDER = 'openai-codex';
const BASE = 'https://chatgpt.com/backend-api';
const ROUTE = routeForArguments(process.argv.slice(2));
const MODEL = ROUTE.model;
const nativeFetch = globalThis.fetch;
globalThis.fetch = (input, init) => {
  const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url);
  if (url.protocol !== 'https:' || url.hostname !== 'chatgpt.com' ||
      !url.pathname.startsWith('/backend-api/')) {
    throw new Error('Network route outside the authorized subscription endpoint');
  }
  return nativeFetch(input, init);
};
// Only OAuth in memory is supplied to Pi. No environment-based API-key fallback.
for (const key of Object.keys(process.env)) {
  if (/(API_KEY|ACCESS_TOKEN|AUTH_TOKEN)$/.test(key)) delete process.env[key];
}

async function modelsForSession() {
  const file = process.env.MARIS_CHATGPT_AUTH_FILE ?? path.join(os.homedir(), '.codex/auth.json');
  const saved = JSON.parse(await fs.readFile(file, 'utf8'));
  if (saved.auth_mode !== 'chatgpt' || !saved.tokens?.access_token) {
    throw new Error('A ChatGPT OAuth login is required; API keys are not accepted');
  }
  const claims = JSON.parse(Buffer.from(saved.tokens.access_token.split('.')[1], 'base64url'));
  if (!(claims.exp * 1000 > Date.now() + 120000)) {
    throw new Error('ChatGPT login expires soon; refresh through the normal login flow');
  }
  const credentials = new InMemoryCredentialStore();
  await credentials.modify(PROVIDER, async () => ({
    type: 'oauth', access: saved.tokens.access_token,
    refresh: saved.tokens.refresh_token, expires: claims.exp * 1000,
  }));
  const models = createModels({credentials});
  let provider = openaiCodexProvider();
  models.setProvider(provider);
  const model = models.getModel(PROVIDER, MODEL);
  if (!model || model.baseUrl !== BASE || model.provider !== PROVIDER) {
    throw new Error('Expected subscription model/endpoint unavailable');
  }
  return {models, model};
}

async function complete(request) {
  if (request.model !== MODEL || request.provider !== PROVIDER) throw new Error('Disallowed model/provider');
  const {timeout_ms, max_output_chars} = request.limits ?? {};
  if (!Number.isInteger(timeout_ms) || timeout_ms < 1000 || timeout_ms > 120000 ||
      !Number.isInteger(max_output_chars) || max_output_chars < 1 || max_output_chars > 65536) {
    throw new Error('Invalid finite request limits');
  }
  const {models, model} = await modelsForSession();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout_ms);
  const evidence = {provider: PROVIDER, requested_model: MODEL, base_url: BASE,
    purpose: ROUTE.purpose, requested_cyber_access_program: ROUTE.cyber,
    pi_ai_version: '1.5.0', api_key_fallback: false, limits: request.limits,
    sampling_requested: {temperature: null, seed: null, reasoning: ROUTE.reasoning}};
  let outputChars = 0;
  try {
    const response = await models.complete(model, request.context, {
      reasoningEffort: ROUTE.reasoning, transport: 'sse', cacheRetention: 'none', maxRetries: 0,
      signal: controller.signal, timeoutMs: timeout_ms,
      toolChoice: request.tool_choice ?? 'auto',
      onPayload(body) {
        if (body.model !== MODEL || body.temperature !== undefined || body.seed !== undefined) {
          throw new Error('Unexpected request model/sampling configuration');
        }
        configurePayload(body, ROUTE);
        evidence.provider_payload = structuredClone(body);
      },
      onProviderStreamEvent(event) {
        if (typeof event?.delta === 'string') outputChars += event.delta.length;
        if (outputChars > max_output_chars) {
          evidence.output_limit_reached = true;
          controller.abort();
        }
        if (event?.response) {
          const r = event.response;
          evidence.server = {id: r.id, model: r.model, temperature: r.temperature ?? null,
            access_programs: r.access_programs ?? null,
            reasoning: r.reasoning ?? null, usage: r.usage ?? null, status: r.status};
        }
      },
    });
    evidence.observed_output_chars = outputChars;
    // Catalog USD estimates are not subscription bills and must not enter results.
    const {cost, ...usage} = response.usage;
    response.usage = usage;
    if (response.errorMessage) response.errorMessage = redact(response.errorMessage);
    if (!['error', 'aborted'].includes(response.stopReason) && !ROUTE.returnedModels.includes(evidence.server?.model)) {
      throw new Error('Returned model differs from the frozen requested model');
    }
    return {response, evidence};
  } finally { clearTimeout(timer); }
}

function redact(value) {
  return String(value).replace(/Bearer\s+\S+/gi, 'Bearer [REDACTED]')
    .replace(/eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/g, '[REDACTED JWT]');
}
for await (const line of readline.createInterface({input: process.stdin})) {
  let request;
  try {
    request = JSON.parse(line);
    const result = await complete(request);
    process.stdout.write(JSON.stringify({id: request.id, ok: true, ...result}) + '\n');
  } catch (error) {
    // No credential contents or arbitrary exception objects in the journal.
    process.stdout.write(JSON.stringify({id: request?.id, ok: false,
      error: redact(error.message).slice(0, 1000)}) + '\n');
  }
}
