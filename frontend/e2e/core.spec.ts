import type { Page } from '@playwright/test'
import { expect, test } from './fixtures'
import { readFile } from 'node:fs/promises'

const password = 'E2E-Password-123'

async function signIn(page: Page, username: string) {
  await page.getByLabel('用户名').fill(username)
  await page.locator('#login-password').fill(password)
  await page.getByRole('button', { name: '登录空间' }).click()
  await expect(page.getByRole('heading', { name: '今日日程' })).toBeVisible()
}

async function signOut(page: Page) {
  await page.getByRole('link', { name: '我的' }).click()
  await page.getByRole('button', { name: '退出当前账号' }).click()
  await expect(page.getByRole('heading', { name: '欢迎回来' })).toBeVisible()
}

async function addTask(page: Page, title: string) {
  await page.getByRole('button', { name: '临时任务', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '添加今日临时任务' })
  await dialog.getByLabel('任务名称').fill(title)
  await dialog.getByRole('button', { name: '添加到今日时间轴' }).click()
  await expect(page.getByRole('checkbox', { name: title, exact: true })).toBeAttached()
}

test.beforeEach(async ({ page }) => {
  await page.goto('/today')
})

test('login, logout, and switch account without leaking the previous account', async ({ page }) => {
  await signIn(page, 'alice')
  const aliceTask = 'Alice isolation ' + Date.now()
  await addTask(page, aliceTask)
  await page.getByLabel('今日手账随笔').fill('Alice draft')
  await page.getByRole('link', { name: '我的' }).click()
  await page.getByRole('button', { name: '保留草稿离开' }).click()
  await expect(page.getByRole('heading', { name: 'alice' })).toBeVisible()

  await signOut(page)
  await signIn(page, 'bob')
  await expect(page.getByRole('button', { name: '查看草稿' })).toHaveCount(0)
  await expect(page.getByText(aliceTask, { exact: true })).toHaveCount(0)
  await signOut(page)
  await signIn(page, 'alice')
  await expect(page.getByRole('button', { name: '查看草稿' })).toBeVisible()
  await expect(page.getByText(aliceTask, { exact: true })).toBeVisible()
})

test('toggle a task and add an adhoc task to today', async ({ page }) => {
  await signIn(page, 'tasks')
  const title = 'Playwright task ' + Date.now()
  await addTask(page, title)
  const task = page.getByRole('checkbox', { name: title })
  await task.check()
  await expect(task).toBeEnabled()
  await page.reload()
  await expect(task).toBeChecked()
  await task.uncheck()
  await expect(task).toBeEnabled()
  await page.reload()
  await expect(task).toBeAttached()
  await expect(task).not.toBeChecked()
})

test('review draft survives refresh and requires explicit restore confirmation', async ({ page }) => {
  await signIn(page, 'draft')
  const reflection = 'Local draft ' + Date.now()
  const editor = page.getByLabel('今日手账随笔')
  const saved = await editor.inputValue()
  await editor.fill(reflection)
  await expect(page.getByText('草稿已保存在此浏览器，尚未提交')).toBeVisible()

  await page.reload()
  await expect(page.getByRole('heading', { name: '今日日程' })).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: '有未提交的复盘草稿' })).toBeVisible()
  await expect(editor).toHaveValue(saved)
  await expect(editor).not.toBeEditable()

  await page.getByRole('button', { name: '查看草稿' }).click()
  const dialog = page.getByRole('dialog', { name: '本地复盘草稿' })
  await expect.poll(() => dialog.getByLabel('复盘草稿内容').inputValue()).toContain(reflection)
  await dialog.getByRole('button', { name: '恢复草稿' }).click()
  await expect(editor).toHaveValue(reflection)
  await page.getByRole('button', { name: '保存今日复盘' }).click()
  await expect(page.getByRole('status').filter({ hasText: '复盘已保存' })).toBeVisible()
  await page.reload()
  await expect(editor).toHaveValue(reflection)
  await expect(editor).toBeEditable()
  await expect(page.getByRole('button', { name: '查看草稿' })).toHaveCount(0)
})

test('download a backup and restore it through the upload confirmation', async ({ page }) => {
  await signIn(page, 'backup')
  const title = 'Backup roundtrip ' + Date.now()
  await addTask(page, title)

  await page.getByRole('link', { name: '我的' }).click()
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toMatch(/^shike-study-.*\.json$/)
  const downloadPath = await download.path()
  if (!downloadPath) throw new Error('Playwright did not persist the backup download')
  const backup = await readFile(downloadPath)

  await page.getByRole('link', { name: '今日' }).click()
  await page.getByRole('article').filter({ hasText: title }).getByRole('button', { name: '删除临时任务' }).click()
  await expect(page.getByText(title, { exact: true })).toHaveCount(0)

  await page.getByRole('link', { name: '我的' }).click()
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: '导入', exact: true }).click()
  await (await chooser).setFiles({
    name: download.suggestedFilename(),
    mimeType: 'application/json',
    buffer: backup,
  })
  const dialog = page.getByRole('dialog', { name: '确认导入并覆盖学习数据' })
  await expect(dialog).toContainText(download.suggestedFilename())
  await dialog.getByRole('button', { name: '确认覆盖导入' }).click()
  await expect(page.getByRole('status').filter({ hasText: '账号学习数据已成功恢复' })).toBeVisible()
  await page.getByRole('link', { name: '今日' }).click()
  await expect(page.getByText(title, { exact: true })).toBeVisible()
})

test('persist appearance and palette preferences', async ({ page }) => {
  await signIn(page, 'theme')
  await page.getByRole('link', { name: '我的' }).click()
  await page.getByRole('group', { name: '明暗模式' }).getByRole('button', { name: '午夜深色' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-appearance', 'dark')
  await page.getByRole('group', { name: '主题氛围色' }).getByRole('button', { name: /青岚翠/ }).click()
  await expect(page.locator('html')).toHaveAttribute('data-palette', 'mint')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-appearance', 'dark')
  await expect(page.locator('html')).toHaveAttribute('data-palette', 'mint')
})

test('shows the server conflict when two devices act on a stale timer revision', async ({ page, browser }) => {
  await signIn(page, 'alice')
  await page.getByRole('link', { name: '专注', exact: true }).click()
  await page.getByRole('group', { name: '计时模式' }).getByRole('button', { name: '正计时' }).click()
  await page.getByRole('button', { name: '开始专注' }).click()
  await expect(page.getByRole('button', { name: '暂停计时' })).toBeVisible()

  const second = await browser.newPage()
  await second.goto(new URL('/today', page.url()).href)
  await signIn(second, 'alice')
  await second.getByRole('link', { name: '专注', exact: true }).click()
  await expect(second.getByRole('button', { name: '暂停计时' })).toBeVisible()

  await page.getByRole('button', { name: '暂停计时' }).click()
  await expect(page.getByRole('button', { name: '继续计时' })).toBeVisible()
  await second.getByRole('button', { name: '结束并记录' }).click()
  await expect(second.getByText('计时状态已在其他设备更新')).toBeVisible()
  await expect(second.getByRole('button', { name: '继续计时' })).toBeVisible()
})

test.describe('mobile', () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })

  test('navigation and task actions fit the viewport', async ({ page }) => {
    await signIn(page, 'mobile')
    const dock = page.getByRole('navigation', { name: '移动导航' })
    await expect(dock).toBeVisible()
    await dock.getByRole('link', { name: '我的' }).tap()
    await expect(page.getByRole('heading', { name: '个人空间' })).toBeVisible()
    const dimensions = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      content: document.documentElement.scrollWidth,
    }))
    expect(dimensions.content).toBeLessThanOrEqual(dimensions.viewport + 1)
    await dock.getByRole('link', { name: '今日' }).tap()
    await expect(page.getByRole('heading', { name: '今日日程' })).toBeVisible()
    const title = 'Mobile task ' + Date.now()
    await addTask(page, title)
    const task = page.getByRole('checkbox', { name: title })
    await task.tap()
    await expect(task).toBeChecked()
    await expect(task).toBeEnabled()
  })
})
