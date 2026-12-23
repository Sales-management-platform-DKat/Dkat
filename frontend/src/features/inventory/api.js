import { apiRequest } from '../../auth-client.js';

export function listInventory({ branchId, keyword = '', page = 1, size = 100, lowStock = false, activeOnly = false, signal } = {}) {
  const params = new URLSearchParams({ page: String(page), size: String(size), lowStock: String(lowStock) });
  if (branchId) params.set('branchId', String(branchId));
  if (keyword) params.set('keyword', keyword);
  if (activeOnly) params.set('activeOnly', 'true');
  return apiRequest(`/inventory?${params}`, signal ? { signal } : undefined);
}

export function listInventoryMovements(filters = {}) {
  const params = new URLSearchParams();
  for (const key of ['branchId', 'variantId', 'type', 'from', 'to', 'page', 'size']) {
    if (filters[key] !== undefined && filters[key] !== null && filters[key] !== '') params.set(key, String(filters[key]));
  }
  return apiRequest(`/inventory/movements?${params}`);
}

export function changeInventory(action, payload) {
  const endpoint = { import: '/inventory/import', export: '/inventory/export', stocktake: '/inventory/stocktake' }[action];
  if (!endpoint) throw new Error('Unsupported inventory action');
  return apiRequest(endpoint, { method: 'POST', body: JSON.stringify(payload) });
}

// Accepts .csv and .xlsx. dryRun=true validates and previews without writing.
export function importInventoryCsv({ branchId, file, dryRun = false, allowDuplicate = false, signal }) {
  branchId = Number(branchId);
  if (!Number.isSafeInteger(branchId) || branchId <= 0) {
    throw new Error('inventory.branchRequired');
  }
  const form = new FormData();
  form.append('file', file);
  const params = new URLSearchParams({ branchId: String(branchId), dryRun: String(dryRun), allowDuplicate: String(allowDuplicate) });
  return apiRequest(`/inventory/import-csv?${params}`, { method: 'POST', body: form, signal });
}
