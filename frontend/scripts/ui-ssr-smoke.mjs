// 用法：node scripts/ui-ssr-smoke.mjs
// 预置 localStorage 桩，再通过 vite SSR 加载 SFC。
const store = new Map()
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
  clear: () => store.clear(),
}

const { createServer } = await import('vite')
const vite = await createServer({
  root: new URL('..', import.meta.url).pathname,
  server: { middlewareMode: true },
  appType: 'custom',
  logLevel: 'error',
})
try {
  const mod = await vite.ssrLoadModule('/scripts/ssr-entry.js')
  await mod
} catch (e) {
  console.error(e)
  process.exit(1)
} finally {
  await vite.close()
}
