/** 系统标识工具：把长发行版名压缩为侧栏可用的短标签 */

/**
 * 将 os-release 的 PRETTY_NAME 压缩为 "发行版 主版本.次版本"。
 * 例：
 *   Ubuntu 24.04.5 LTS        -> Ubuntu 24.04
 *   Debian GNU/Linux 12 (bookworm) -> Debian 12
 *   Rocky Linux 9.3 (Blue Onyx)    -> Rocky 9.3
 *   Arch Linux                -> Arch
 */
export function shortenOs(name) {
  if (!name || typeof name !== 'string') return 'Linux'
  const text = name.trim()
  if (!text) return 'Linux'

  // 标准形态：名称 + 版本号。名称允许含 "/"（如 "Debian GNU/Linux"）
  const withVersion = text.match(/^([A-Za-z][\w.\-/ ]*?)\s+(\d+)(?:\.(\d+))?/)
  if (withVersion) {
    const rawName = withVersion[1]
      .replace(/\s*GNU\/Linux\s*/i, ' ')
      // 仅去掉前有空格的 "Linux"（"Rocky Linux" -> "Rocky"），
      // 不能误伤连写品牌名（"AlmaLinux" 不能被切成 "Alma"）
      .replace(/\s+Linux\s*$/i, '')
      .trim()
    const major = withVersion[2]
    const minor = withVersion[3]
    return minor ? `${rawName} ${major}.${minor}` : `${rawName} ${major}`
  }

  // 无版本号：取首个词
  const first = text.split(/[\s(（]/)[0]
  return first || 'Linux'
}

/** 根据 os_name 与架构拼出侧栏副标题；架构信息缺失时只显示系统名 */
export function osBadge(osName, arch) {
  const base = shortenOs(osName)
  return arch ? `${base} · ${arch}` : base
}
