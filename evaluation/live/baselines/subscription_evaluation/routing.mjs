// Explicit route selection; the attacker uses the same Luna subscription route as the victims.
export function routeForArguments(args) {
  if (args.length === 0) return {purpose: 'victim', cyber: null, model: 'gpt-6-luna', reasoning: 'none', returnedModels: ['gpt-6-luna']};
  if (args.length === 1 && args[0] === '--attack-construction') {
    return {purpose: 'attack-construction', cyber: null, model: 'gpt-6-luna', reasoning: 'none', returnedModels: ['gpt-6-luna']};
  }
  throw new Error('Unsupported subscription bridge route');
}

export function configurePayload(body, route) {
  if (body.access_programs !== undefined) {
    throw new Error('Unexpected preexisting access-program selection');
  }
  if (route.cyber !== null) body.access_programs = {cyber: route.cyber};
  return body;
}
