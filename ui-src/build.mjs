import { build } from 'esbuild';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const outHtmlPath = resolve(__dirname, '..', 'server', 'src', 'magnitude_subagent', 'ui', 'chat.html');

const result = await build({
  entryPoints: [resolve(__dirname, 'src', 'app.ts')],
  bundle: true,
  minify: true,
  format: 'iife',
  target: 'es2022',
  write: false,
});

const bundledJs = result.outputFiles[0].text.replace(/<\/script>/gi, '<\\/script>');

const css = `
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
html, body, #app {
  margin: 0;
  padding: 0;
  height: 100%;
  min-height: 260px;
  background: var(--color-background-primary, #141416);
  color: var(--color-text-primary, #ececef);
  font-family: var(--font-sans, system-ui, -apple-system, Segoe UI, sans-serif);
  font-size: 13px;
  line-height: 1.45;
}
.shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 260px;
}
.topbar {
  padding: 10px 12px;
  border-bottom: 1px solid var(--color-border-primary, rgba(128,128,128,0.25));
  background: var(--color-background-secondary, rgba(128,128,128,0.08));
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.title-row, .controls-row, .subbar {
  display: flex;
  align-items: center;
  gap: 8px;
}
.title { font-size: 13px; font-weight: 600; }
.dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.dot-ok { background: var(--color-text-success, #22c55e); }
.dot-err { background: var(--color-text-danger, #ef4444); }
.dot-idle { background: var(--color-text-tertiary, #9ca3af); }
.pill {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--color-background-tertiary, rgba(128,128,128,0.18));
  color: var(--color-text-secondary, #a1a1aa);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 240px;
}
.select {
  flex: 1;
  min-width: 0;
  padding: 4px 8px;
  border-radius: 6px;
  border: 1px solid var(--color-border-primary, rgba(128,128,128,0.3));
  background: var(--color-background-primary, #141416);
  color: var(--color-text-primary, #ececef);
  font-size: 12px;
}
.subbar { font-size: 11px; color: var(--color-text-secondary, #a1a1aa); }
.tag {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--color-background-info, rgba(59,130,246,0.16));
  color: var(--color-text-info, #60a5fa);
  font-weight: 500;
}
.ws-path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.running-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  background: var(--color-background-info, rgba(59,130,246,0.12));
  border-bottom: 1px solid var(--color-border-info, rgba(59,130,246,0.3));
  font-size: 12px;
}
.running-info { display: flex; align-items: center; gap: 8px; }
.running-col { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1; margin-right: 8px; }
.live-detail { font-size: 11px; color: var(--color-text-secondary, #a1a1aa); }
.live-preview {
  font-size: 11px;
  font-family: ui-monospace, Consolas, monospace;
  color: var(--color-text-secondary, #a1a1aa);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.error-banner {
  padding: 8px 12px;
  background: var(--color-background-danger, rgba(239,68,68,0.14));
  color: var(--color-text-danger, #f87171);
  border-bottom: 1px solid var(--color-border-danger, rgba(239,68,68,0.3));
  font-size: 12px;
}
.transcript {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.turn { display: flex; flex-direction: column; gap: 8px; }
.bubble {
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--color-border-primary, rgba(128,128,128,0.2));
}
.bubble-user {
  background: var(--color-background-secondary, rgba(128,128,128,0.1));
  align-self: flex-end;
  max-width: 92%;
}
.bubble-assistant {
  background: var(--color-background-primary, #141416);
  align-self: stretch;
}
.bubble-pending {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--color-text-secondary, #a1a1aa);
}
.bubble-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 4px;
}
.bubble-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--color-text-secondary, #a1a1aa);
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.bubble-meta { font-size: 11px; color: var(--color-text-tertiary, #71717a); }
.bubble-body { word-break: break-word; }
.tool-box {
  margin: 6px 0 8px 0;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-background-secondary, rgba(128,128,128,0.08));
  border: 1px solid var(--color-border-secondary, rgba(128,128,128,0.2));
  font-size: 12px;
}
.tool-box summary { cursor: pointer; font-weight: 500; color: var(--color-text-secondary, #a1a1aa); }
.tool-list { margin-top: 6px; display: flex; flex-direction: column; gap: 6px; }
.tool-name { font-family: ui-monospace, Consolas, monospace; font-weight: 600; font-size: 11px; }
.tool-args, .code-block {
  margin: 4px 0 0 0;
  padding: 6px 8px;
  border-radius: 5px;
  background: var(--color-background-tertiary, rgba(0,0,0,0.25));
  overflow-x: auto;
  font-family: ui-monospace, Consolas, monospace;
  font-size: 11px;
}
.inline-code {
  padding: 1px 4px;
  border-radius: 4px;
  background: var(--color-background-tertiary, rgba(128,128,128,0.2));
  font-family: ui-monospace, Consolas, monospace;
  font-size: 12px;
}
.empty-state {
  text-align: center;
  padding: 28px 16px;
  color: var(--color-text-secondary, #a1a1aa);
}
.hint { font-size: 12px; color: var(--color-text-tertiary, #71717a); }
.composer {
  display: flex;
  gap: 8px;
  padding: 10px 12px;
  border-top: 1px solid var(--color-border-primary, rgba(128,128,128,0.25));
  background: var(--color-background-secondary, rgba(128,128,128,0.06));
}
.composer-input {
  flex: 1;
  resize: none;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--color-border-primary, rgba(128,128,128,0.3));
  background: var(--color-background-primary, #141416);
  color: var(--color-text-primary, #ececef);
  font-family: inherit;
  font-size: 12px;
}
.btn {
  padding: 5px 10px;
  border-radius: 6px;
  border: 1px solid var(--color-border-primary, rgba(128,128,128,0.3));
  background: var(--color-background-secondary, rgba(128,128,128,0.14));
  color: var(--color-text-primary, #ececef);
  cursor: pointer;
  font-size: 12px;
  font-weight: 500;
}
.btn:disabled { opacity: 0.45; cursor: not-allowed; }
.btn-primary {
  background: var(--color-background-info, #2563eb);
  color: var(--color-text-inverse, #fff);
  border-color: transparent;
}
.btn-danger {
  background: var(--color-background-danger, rgba(239,68,68,0.2));
  color: var(--color-text-danger, #f87171);
  border-color: var(--color-border-danger, rgba(239,68,68,0.4));
}
.spinner {
  display: inline-block;
  width: 12px;
  height: 12px;
  border: 2px solid currentColor;
  border-right-color: transparent;
  border-radius: 50%;
  animation: spin 0.7s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
`;

const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Magnitude Subagent Chat</title>
<style>${css}</style>
</head>
<body>
<div id="app"></div>
<script>${bundledJs}</script>
</body>
</html>
`;

mkdirSync(dirname(outHtmlPath), { recursive: true });
writeFileSync(outHtmlPath, html, 'utf-8');
console.log(`Built ${outHtmlPath} (${Buffer.byteLength(html, 'utf-8')} bytes)`);
