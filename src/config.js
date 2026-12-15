export function resolveApiBase(env = import.meta.env) {
  if (env.VITE_API_BASE) return env.VITE_API_BASE
  return env.DEV ? 'http://localhost:3001' : ''
}

export const API_BASE = resolveApiBase()
