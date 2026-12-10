// ArtLens API docs for the team (#307): Swagger UI, self-hosted (vendor/swagger-ui, pinned in
// package.json). The spec comes from /v1/team/openapi.json with the team key from this tab's
// sessionStorage; "Try it out" sends the same key, only to the ArtLens API, only in X-Team-Key.
'use strict';

const API = 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech';
const STORE = 'artlens-team-key';
const status = (text) => {
  document.getElementById('api-status').textContent = text;
};
const problem = (text) => {
  status('');
  document.getElementById('api-error').textContent = text;
};
const KEY_SHAPE = /^[A-Za-z0-9_-]{20,256}$/;

async function start() {
  const key = sessionStorage.getItem(STORE);
  if (!key || !KEY_SHAPE.test(key)) {
    sessionStorage.removeItem(STORE);
    window.location.replace('/team');
    return;
  }
  let spec;
  try {
    const response = await fetch(`${API}/v1/team/openapi.json`, {
      headers: { 'X-Team-Key': key },
      mode: 'cors',
      credentials: 'omit',
      cache: 'no-store',
      referrerPolicy: 'no-referrer',
    });
    if (response.status === 401 || response.status === 403) {
      sessionStorage.removeItem(STORE);
      window.location.replace('/team');
      return;
    }
    if (!response.ok) throw new Error(String(response.status));
    spec = await response.json();
  } catch {
    problem('The API docs could not be loaded. Try again shortly.');
    return;
  }
  spec.servers = [{ url: API }];
  window.SwaggerUIBundle({
    spec,
    domNode: document.getElementById('swagger'),
    deepLinking: false,
    validatorUrl: null,
    tryItOutEnabled: false,
    requestInterceptor: (request) => {
      // The key goes only to the ArtLens API, never to any other address.
      if (new URL(request.url).origin === API) request.headers['X-Team-Key'] = key;
      return request;
    },
  });
  status('');
}

start();
