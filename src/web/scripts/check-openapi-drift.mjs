import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const root = resolve(import.meta.dirname, '..', '..', '..');
const backendRoutes = await readFile(resolve(root, 'src/backend/aiops_its/integrations/api.py'), 'utf8');
const frontendClient = await readFile(resolve(root, 'src/web/src/api/integrations.ts'), 'utf8');
const frontendTypes = await readFile(resolve(root, 'src/web/src/api/types.ts'), 'utf8');

const routeContracts = [
  ['/catalog', 'fetchIntegrationCatalog'],
  ['/installations/{provider_id}/install', 'installIntegration'],
  ['/installations/{provider_id}/upgrade', 'upgradeIntegration'],
  ['/installations/{provider_id}/rollback', 'rollbackIntegration'],
  ['/installations/{provider_id}/disable', 'disableIntegration'],
  ['/connections', 'listIntegrationConnections'],
  ['/connections', 'createIntegrationConnection'],
  ['/connections/{connection_id}', 'updateIntegrationConnection'],
  ['/connections/{connection_id}', 'deleteIntegrationConnection'],
  ['/connections/{connection_id}/test', 'testIntegrationConnection'],
  ['/bindings', 'listIntegrationBindings'],
  ['/bindings/{capability}', 'setIntegrationBinding'],
  ['/operations/{operation_id}', 'fetchIntegrationOperation'],
  ['/health', 'listIntegrationHealth'],
  ['/audit-events', 'listIntegrationAuditEvents'],
];

const missing = routeContracts.flatMap(([route, clientSymbol]) => {
  const backendRoute = route.replaceAll('{provider_id}', '{provider_id}').replaceAll('{connection_id}', '{connection_id}').replaceAll('{operation_id}', '{operation_id}');
  return [
    backendRoutes.includes(`"${backendRoute}"`) ? null : `backend route ${route}`,
    frontendClient.includes(clientSymbol) ? null : `frontend client ${clientSymbol}`,
  ].filter(Boolean);
});

for (const required of ['notifications: NotificationStatusInfo[]', "channel: 'TELEGRAM' | 'ONCALL'"]) {
  if (!frontendTypes.includes(required)) missing.push(`frontend alert contract ${required}`);
}

if (missing.length) {
  console.error(`OpenAPI contract drift detected:\n- ${missing.join('\n- ')}`);
  process.exit(1);
}

console.log(`OpenAPI drift check passed (${routeContracts.length} integration routes + notifications[]).`);
