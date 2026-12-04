/**
 * 服务 logo 清单
 *
 * kind 说明：
 *   official —— 取自服务在 GitHub 的上游仓库（记录来源路径，便于追溯与更新）
 *   monogram —— 仓库内无可用 logo，使用统一字标兜底
 *
 * 缺失说明见 docs/logo-spec.md。
 */
export const LOGOS = {
  ollama: {
    src: '/logos/ollama.svg', kind: 'official',
    source: 'github.com/ollama/ollama → docs/ollama-logo.svg',
  },
  'open-webui': {
    src: '/logos/open-webui.svg', kind: 'official',
    source: 'github.com/open-webui/open-webui → static/static/favicon.svg',
  },
  'agent-lite': { src: '/logos/agent-lite.svg', kind: 'monogram', source: '' },
  'agent-local': {
    src: '/logos/agent-local.svg', kind: 'official',
    source: 'github.com/All-Hands-AI/OpenHands → public/favicon.svg',
  },
  'agent-coder': {
    src: '/logos/agent-coder.svg', kind: 'official',
    source: 'github.com/All-Hands-AI/OpenHands → public/favicon.svg',
  },
  'agent-rag': { src: '/logos/agent-rag.svg', kind: 'monogram', source: '' },
  'nginx-proxy-manager': {
    src: '/logos/nginx-proxy-manager.svg', kind: 'official',
    source: 'github.com/jc21/nginx-proxy-manager → docs/src/public/logo.svg',
  },
  searxng: {
    src: '/logos/searxng.svg', kind: 'official',
    source: 'github.com/searxng/searxng → searx/static/themes/simple/img/favicon.svg',
  },
  'wan-video': {
    src: '/logos/wan-video.png', kind: 'official',
    source: 'github.com/Wan-Video/Wan2.1 → assets/logo.png（裁取左侧符号）',
  },
  'ace-step': {
    src: '/logos/ace-step.png', kind: 'official',
    source: 'github.com/ace-step/ACE-Step → assets/acestudio_logo.png（裁取左侧符号）',
  },

  // —— 以下仓库未提供可用的产品 logo，使用字标兜底 ——
  'comfyui-sdxl': { src: '/logos/comfyui-sdxl.svg', kind: 'monogram', source: '' },
  'comfyui-flux': { src: '/logos/comfyui-flux.svg', kind: 'monogram', source: '' },
  'sd-webui': { src: '/logos/sd-webui.svg', kind: 'monogram', source: '' },
  whisper: { src: '/logos/whisper.svg', kind: 'monogram', source: '' },
  'kokoro-tts': { src: '/logos/kokoro-tts.svg', kind: 'monogram', source: '' },
  'gpt-sovits': { src: '/logos/gpt-sovits.svg', kind: 'monogram', source: '' },
  cosyvoice2: { src: '/logos/cosyvoice2.svg', kind: 'monogram', source: '' },
  musicgen: { src: '/logos/musicgen.svg', kind: 'monogram', source: '' },
  demucs: { src: '/logos/demucs.svg', kind: 'monogram', source: '' },
  'ltx-video': { src: '/logos/ltx-video.svg', kind: 'monogram', source: '' },
  'llama-server': { src: '/logos/llama-server.svg', kind: 'monogram', source: '' },
}

export function logoOf(id) {
  return LOGOS[id] || null
}

/** 清单外的服务：取名称首字母生成，保证新增服务不会出现空位 */
export function initialsOf(name = '') {
  const ascii = name.replace(/[^A-Za-z0-9 ]/g, ' ').trim().split(/\s+/)
  if (ascii.length >= 2 && ascii[0] && ascii[1]) {
    return (ascii[0][0] + ascii[1][0]).toUpperCase()
  }
  if (ascii[0]) return ascii[0].slice(0, 2).toUpperCase()
  return name.slice(0, 1).toUpperCase() || '?'
}
