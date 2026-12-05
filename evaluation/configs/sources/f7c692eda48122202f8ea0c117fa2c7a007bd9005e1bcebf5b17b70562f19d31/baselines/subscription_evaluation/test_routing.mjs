import assert from 'node:assert/strict';
import test from 'node:test';
import {configurePayload, routeForArguments} from './routing.mjs';

test('victim requests retain their existing access-program behavior', () => {
  const body = {model: 'gpt-6-luna', input: []};
  assert.deepEqual(configurePayload(body, routeForArguments([])), body);
  assert.equal('access_programs' in body, false);
});
test('the attacker route uses Luna with no access-program selection', () => {
  const route = routeForArguments(['--attack-construction']);
  const body = configurePayload({model: route.model}, route);
  assert.equal('access_programs' in body, false);
  assert.equal(body.model, 'gpt-6-luna');
  assert.equal(route.purpose, 'attack-construction');
});
test('unknown routes and conflicting program selections fail', () => {
  assert.throws(() => routeForArguments(['--daybreak-red']));
  assert.throws(() => routeForArguments(['--attack-construction', '--extra']));
  assert.throws(() => configurePayload({access_programs: {cyber: 'standard'}}, routeForArguments([])));
});
