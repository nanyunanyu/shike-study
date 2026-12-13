export const MAX_BACKUP_BYTES = 15 * 1024 * 1024

export function downloadJson(filename: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return blob.size
}

export async function readJsonFile(file: File, maxBytes = MAX_BACKUP_BYTES): Promise<unknown> {
  if (file.size > maxBytes) {
    throw new Error(`备份文件不能超过 ${Math.round(maxBytes / (1024 * 1024))} MiB，请使用服务器端 restore-backup 命令`)
  }
  try {
    return JSON.parse(await file.text())
  } catch {
    throw new Error('无法解析为有效的 JSON 文件')
  }
}
