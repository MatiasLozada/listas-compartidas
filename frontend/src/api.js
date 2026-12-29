const base = import.meta.env.VITE_API_URL || '/api/v1';
const unavailable = 'No se pudo conectar con la API. Revisá que el backend esté iniciado.';

export async function api(path, { code, method = 'GET', body, signal } = {}) {
  let response;
  try {
    response = await fetch(base + path, {
      method, signal, credentials: 'same-origin',
      headers: { ...(body ? { 'Content-Type': 'application/json' } : {}), ...(code ? { 'X-Room-Code': code } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {})
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error(unavailable);
  }
  if (response.status >= 500) throw new Error(unavailable);
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error('La API devolvió una respuesta inesperada. Revisá la configuración del servidor.');
  }
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : 'Revisá los campos ingresados.');
    error.status = response.status;
    throw error;
  }
  return data;
}
