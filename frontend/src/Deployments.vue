<script setup lang="ts">
import { inject } from 'vue'
const can = inject<(key:string)=>boolean>('can',()=>false)
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter, type LocationQueryRaw } from 'vue-router'
import { api } from './api'
import { deploymentLocation, type DeploymentSection } from './deploymentRoutes'
import DeploymentCheckContent from './DeploymentCheckContent.vue'
import GitLabRefPicker from './GitLabRefPicker.vue'
import type { DeploymentCheckItem as Item } from './types'

const props = defineProps<{ admin: boolean; section: DeploymentSection; memberId?: number | null; readOnlyMemos?: boolean }>()

const copiedId = ref<number | null>(null)
let copyTimer: number | undefined

// 直接复制原文，保留列表省略的内容和换行。
async function copyUpgrade(id: number, content: string) {
  try {
    await navigator.clipboard.writeText(content)
    copiedId.value = id
    window.clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => { copiedId.value = null }, 1800)
  } catch {
    window.prompt('无法自动复制，请手动复制升级内容', content)
  }
}

interface Version {
  id: number; number: string; branch: string | null; branch_url: string | null; sha: string | null
  tag: string | null; tag_url: string | null; tag_sha: string | null
}
interface GitLabRef { name: string; sha: string }
type CommitMessages = { requires_recent_confirmation: true } | { messages: string[] }
interface Project { id: number; name: string; level: string | null; network: string | null; sites: string[] }
interface Plan {
  id: number; project_id: number; project_name: string; site: string; network: string
  version: Version; from_version: Version | null; status: 'baseline' | 'draft' | 'ready' | 'succeeded' | 'failed' | 'cancelled'
  scheduled_at: string | null; upgrade_content: string; deployed_at: string | null; rolled_back_at: string | null
  confirmed_by: string | null; revision: number; checklist_count: number; can_confirm: boolean
}
interface Detail extends Plan { items: Item[] }
interface PlanPage { items: Plan[]; total: number; page: number; page_size: number }
interface Target { project_id: number; site: string; current?: Plan; planned?: Plan }
interface MemoTarget { site: string; version: string | null; status: string | null; scheduled_at: string | null; deployed_at: string | null; done: boolean; item_id: number | null; plan_id: number | null; can_complete: boolean; baseline_covered: boolean }
interface MemoAttachment { id: number; name: string; size: number }
interface Memo { id: number; created_at: string; updated_at: string | null; project_id: number; title: string; notes: string; version: Version | null; network: string; done: boolean; targets: MemoTarget[]; attachments: MemoAttachment[] }
interface Overview { projects: Project[]; history_projects: { id: number; name: string }[]; sites: Record<string, string>; networks: Record<string, string>; targets: Target[] }
type FormMode = 'plan' | 'baseline' | 'memo'
type PlanScope = 'open' | 'history'

const route = useRoute(), router = useRouter()
const states = { baseline: '基线补录', draft: '待确认清单', ready: '待发版', succeeded: '发版成功', failed: '发版失败', cancelled: '已取消' }
const tab = computed(() => props.section)
const routePlan = computed(() => {
  const plan = route.query.plan
  const id = typeof plan === 'string' ? Number(plan) : 0
  return route.name === 'deployments-plans' && Number.isSafeInteger(id) && id > 0 ? id : null
})
const overview = ref<Overview>({ projects: [], history_projects: [], sites: {}, networks: {}, targets: [] })
const planList = ref<PlanPage>({ items: [], total: 0, page: 1, page_size: 20 })
interface MemoPage { items: Memo[]; total: number; page: number; page_size: number }
const memoList = ref<MemoPage>({ items: [], total: 0, page: 1, page_size: 20 })
const memoPages = computed(() => Math.max(1, Math.ceil(memoList.value.total / memoList.value.page_size)))
const memoProject = ref(''), memoVersion = ref(''), memoSearch = ref('')
const memoRows = ref<HTMLElement | null>(null)
const memoDialog = ref<HTMLDialogElement | null>(null)
const selectedMemo = ref<Memo | null>(null)
// 附件可从列表直接打开，沿用备注详情的下载地址和访问权限。
const memoTitles = { notes: '备忘备注', progress: '发版进度' }
const memoView = ref<keyof typeof memoTitles>('notes')
const memoTime = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Shanghai', timeStyle: 'medium' })
function locationText(memo: Memo) { return memo.targets.map(t => siteName(t.site)).join('、') }
function doneCount(memo: Memo) { return memo.targets.filter(target => target.done).length }
function shortNotes(notes: string) {
  const chars = Array.from(notes)
  return chars.length > 14 ? chars.slice(0, 14).join('') + '…' : notes
}
function showMemo(memo: Memo, view: keyof typeof memoTitles) {
  selectedMemo.value = memo
  memoView.value = view
  memoDialog.value?.showModal()
}
const archived = ref<Version | null>(null)
const archiveOptions = ref<Pick<Version, 'id' | 'number'>[]>([])
const pageCount = computed(() => Math.max(1, Math.ceil(planList.value.total / planList.value.page_size)))
const detail = ref<Detail | null>(null), removedIds = ref<number[]>([])
type PlanOperation = 'edit' | 'history-refs' | 'result'
const operation = ref<PlanOperation>('edit'), actionPlan = ref<Plan | null>(null)
const schedule = ref(''), detailContent = ref(''), actual = ref(''), outcome = ref<'succeeded' | 'failed' | ''>('')
const editNumber = ref(''), editBranch = ref<GitLabRef | null>(null), editTag = ref<GitLabRef | null>(null)
const editBranchPicker = ref<InstanceType<typeof GitLabRefPicker> | null>(null), editTagPicker = ref<InstanceType<typeof GitLabRefPicker> | null>(null)
const overviewLevel = ref('regional'), overviewSite = ref(''), overviewNetwork = ref(''), projectSearch = ref('')
const planScopes = ref<PlanScope[]>(['open'])
const planFilters = reactive({ project_id: '', site: '', network: '', version: '', start: '', end: '', status: '' })
const filterKeys = Object.keys(planFilters) as Array<keyof typeof planFilters>
const planPage = computed(() => {
  const page = Number(route.query.page)
  return Number.isSafeInteger(page) && page > 0 ? page : 1
})
const planSearch = computed(() => {
  const query = new URLSearchParams({ page: String(planPage.value) })
  for (const key of ['include_open', 'history', ...filterKeys]) {
    const value = route.query[key]
    if (typeof value === 'string' && value) query.set(key, value)
  }
  return query.toString()
})
const listKey = computed(() => tab.value === 'plans' ? planSearch.value : tab.value)
const memoStatus = ref('pending')
const editor = ref<HTMLDialogElement | null>(null), planDialog = ref<HTMLDialogElement | null>(null)
const operationDialog = ref<HTMLDialogElement | null>(null), itemDialog = ref<HTMLDialogElement | null>(null)
const activeItem = ref<Item | null>(null)
const mode = ref<FormMode>('memo'), editingMemo = ref<number | null>(null)
const projectId = ref<number | null>(null), versionId = ref<number | null>(null), sites = ref<string[]>([])
const title = ref(''), notes = ref(''), timestamp = ref(''), upgradeContent = ref('')
const memoNotesLimit = 5000
const attachmentBytesLimit = 100 * 1024 * 1024
const memoNotesLength = computed(() => Array.from(notes.value).length)
const memoNotesTooLong = computed(() => memoNotesLength.value > memoNotesLimit)
const keptAttachments = ref<MemoAttachment[]>([]), removedAttachmentIds = ref<number[]>([])
const pendingAttachments = ref<File[]>([])
const attachmentError = ref('')
const draggingFiles = ref(false)
const versions = ref<Version[]>([])
const newVersion = ref(false), number = ref('')
const planNumberPattern = /^[1-9][0-9]*(\.[1-9][0-9]*){2}$/
const planVersions = computed(() => versions.value.filter(item => planNumberPattern.test(item.number)))

// 输入过程中允许停在分隔点，非法输入或粘贴时保留原版本号。
function inputPlanNumber(event: Event) {
  const input = event.target as HTMLInputElement
  const parts = input.value.split('.')
  if (parts.length <= 3 && parts.every((part, i) => (!part && i === parts.length - 1) || /^[1-9][0-9]*$/.test(part))) {
    number.value = input.value
  } else {
    input.value = number.value
  }
}
// 选择或完整输入已发布版本时，按版本 ID 复用历史记录。
const publishedVersion = computed(() => mode.value === 'plan'
  ? versions.value.find(item => item.number === number.value) : undefined)
const branch = ref<GitLabRef | null>(null), tag = ref<GitLabRef | null>(null)
const mergeSource = ref<GitLabRef | null>(null), mergeTarget = ref<GitLabRef | null>(null)
const configDialog = ref<HTMLDialogElement>(), branchDialog = ref<HTMLDialogElement>()
const baseBranch = ref<GitLabRef | null>(null)
const pendingBranch = ref(''), creatingSource = ref<boolean | null>(null)
const repositoryKey = ref(0), repositoryFeedback = ref('')
const branchPicker = ref<InstanceType<typeof GitLabRefPicker> | null>(null), tagPicker = ref<InstanceType<typeof GitLabRefPicker> | null>(null)
const busy = ref(false), error = ref(''), feedback = ref('')
let loadedList: string | undefined, handledPlan: number | null = null

const projects = computed(() => overview.value.projects)
const configured = computed(() => projects.value.filter(project => project.sites.length))
const pendingProjects = computed(() => projects.value.filter(project => !project.sites.length))
const project = computed(() => projects.value.find(item => item.id === projectId.value))
const siteEntries = computed(() => Object.entries(overview.value.sites))
const siteRows = computed(() => siteEntries.value.filter(([site]) => overviewLevel.value === 'national'
  ? site === 'national' : site !== 'national' && (!overviewSite.value || site === overviewSite.value)))
const overviewProjects = computed(() => configured.value.filter(item => item.level === overviewLevel.value
  && (!overviewNetwork.value || item.network === overviewNetwork.value)
  && item.name.toLowerCase().includes(projectSearch.value.trim().toLowerCase())))
const targets = computed(() => new Map(overview.value.targets.map(item => [`${item.project_id}/${item.site}`, item])))
const planProjects = computed(() => [...new Map([
  ...overview.value.history_projects.map(row => [row.id, row.name] as const),
  ...projects.value.map(row => [row.id, row.name] as const),
]).entries()])
function isEditable(plan: Plan) { return plan.status === 'draft' || plan.status === 'ready' }
const planStatuses = ['draft', 'ready', 'baseline', 'succeeded', 'failed'] as const
const editable = computed(() => !!detail.value && isEditable(detail.value))
const kept = computed(() => detail.value?.items.filter(item => !removedIds.value.includes(item.id)) || [])
const checklistChanged = computed(() => detail.value?.items.some(item => item.removed !== removedIds.value.includes(item.id)))
const formTitle = computed(() => mode.value === 'plan' ? '新增发版计划' : mode.value === 'baseline' ? '补录部署基线' : editingMemo.value ? '编辑备忘' : '新增备忘')
const dateFormat = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' })

function dateText(value: string | null) { return value ? dateInput(value) : '未知' }
function dateInput(value: string | null) { return dateFormat.format(value ? new Date(value) : new Date()) }
// 日期按北京时间保存为日初，沿用现有接口的带时区时间格式。
function datePayload(value: string) { return value ? `${value}T00:00:00+08:00` : null }
function projectName(id: number) { return projects.value.find(row => row.id === id)?.name || `项目 #${id}` }
function siteName(site: string) { return overview.value.sites[site] || site }
function networkName(network: string | null) { return network ? overview.value.networks[network] || network : '待配置' }
function target(project: Project, site: string) { return targets.value.get(`${project.id}/${site}`) }

async function run(work: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  feedback.value = ''
  try { await work() } catch (cause) { error.value = (cause as Error).message }
  finally { busy.value = false }
}

async function loadOverview() { overview.value = await api<Overview>('/deployments/overview') }
async function loadPlans() {
  const search = planSearch.value
  const result = await api<PlanPage>(`/deployments/plans?${search}`)
  if (route.name !== 'deployments-plans' || planSearch.value !== search) return
  planList.value = result
  if (result.page !== planPage.value) {
    await router.replace(deploymentLocation('plans', { ...route.query, page: result.page > 1 ? result.page : undefined }))
    loadedList = listKey.value
  }
}
async function loadMemos(page = memoList.value.page) {
  const params = new URLSearchParams(memoSearch.value)
  params.set('page', String(page))
  params.set('status', memoStatus.value)
  if (props.memberId) params.set('user_id', String(props.memberId))
  memoList.value = await api<MemoPage>(`/deployments/memos?${params}`)
  // 进度弹窗勾选后同步最新数据，完成后若已移出筛选结果则关闭。
  if (selectedMemo.value) {
    const current = memoList.value.items.find(memo => memo.id === selectedMemo.value?.id)
    if (current) selectedMemo.value = current
    else memoDialog.value?.close()
  } else if (memoRows.value) memoRows.value.scrollTop = 0
}
function searchMemos(reset = false) {
  if (reset) { memoProject.value = ''; memoVersion.value = ''; memoStatus.value = 'pending' }
  // 翻页沿用已提交的条件，不带入尚未查询的输入。
  const params = new URLSearchParams()
  if (memoProject.value) params.set('project_id', memoProject.value)
  if (memoVersion.value) params.set('version', memoVersion.value)
  memoSearch.value = params.toString()
  void run(() => loadMemos(1))
}
async function loadTab() {
  if (tab.value === 'overview') await loadOverview()
  if (tab.value === 'plans') await loadPlans()
  if (tab.value === 'memos') await loadMemos()
}
async function showSection(next: DeploymentSection, query?: LocationQueryRaw) {
  await router.push(deploymentLocation(next, query))
  await nextTick()
  await loadRoute(true)
}
let planSearchTimer: number | undefined
function searchPlans() {
  window.clearTimeout(planSearchTimer)
  planSearchTimer = undefined
  if (busy.value) {
    planSearchTimer = window.setTimeout(searchPlans, 150)
    return
  }
  const hasOpen = planScopes.value.includes('open'), hasHistory = planScopes.value.includes('history')
  const query = Object.fromEntries(filterKeys.filter(key => planFilters[key]).map(key => [key, planFilters[key]]))
  // 旧历史链接只传 history=true 时继续显示历史记录。
  if (hasHistory) query.history = 'true'
  if (hasOpen === hasHistory) query.include_open = String(hasOpen)
  void run(() => showSection('plans', query))
}
// 版本号输入时防抖查询，其余筛选条件变更后立即查询。
function schedulePlanSearch() {
  window.clearTimeout(planSearchTimer)
  planSearchTimer = window.setTimeout(searchPlans, 300)
}
function goToPlanPage(page: number) {
  void run(() => showSection('plans', { ...route.query, page: page > 1 ? page : undefined }))
}
function showHistory(projectId: number, site: string) {
  void run(() => showSection('plans', { history: 'true', project_id: projectId, site }))
}
async function loadRoute(refresh = false) {
  const key = listKey.value
  if (key !== loadedList || refresh) {
    loadedList = key
    if (tab.value === 'plans') {
      // 恢复链接中的筛选条件，便于刷新、分享和浏览器前进后退。
      const query = new URLSearchParams(planSearch.value)
      const hasHistory = query.get('history') === 'true'
      const hasOpen = (query.get('include_open') ?? String(!hasHistory)) === 'true'
      planScopes.value = [...(hasOpen ? ['open' as const] : []), ...(hasHistory ? ['history' as const] : [])]
      for (const key of filterKeys) planFilters[key] = query.get(key) || ''
    }
    await loadTab()
  }
  const plan = routePlan.value
  if (plan !== handledPlan) {
    handledPlan = plan
    itemDialog.value?.close()
    if (planDialog.value?.open) planDialog.value.close()
    if (plan) await loadDetail(plan)
  }
}
onMounted(() => run(async () => {
  await loadOverview()
  loadedList = 'overview'
  await loadRoute()
}))
watch([listKey, routePlan, busy], () => {
  if (!busy.value && (listKey.value !== loadedList || routePlan.value !== handledPlan)) {
    void run(() => loadRoute())
  }
})
watch(tab, () => {
  window.clearTimeout(planSearchTimer)
  planSearchTimer = undefined
})

function setDetail(value: Detail, keepSelection = false) {
  const previous = new Map(detail.value?.items.map(item => [item.id, item.removed]))
  const selected = new Set(removedIds.value)
  removedIds.value = value.items.filter(item => keepSelection && previous.get(item.id) === item.removed
    ? selected.has(item.id) : item.removed).map(item => item.id)
  detail.value = value
}
async function loadDetail(id: number) {
  const plan = await api<Detail>(`/deployments/plans/${id}`)
  if (routePlan.value !== id) return
  setDetail(plan)
  await nextTick()
  if (routePlan.value === id && !planDialog.value?.open) planDialog.value?.showModal()
}
function openDetail(id: number) {
  const query = route.name === 'deployments-plans' ? route.query : {}
  void router.push(deploymentLocation('plans', { ...query, plan: id }))
}
function closeDetail() {
  if (planDialog.value?.open) return
  itemDialog.value?.close()
  if (!routePlan.value || routePlan.value !== detail.value?.id) return
  const query = { ...route.query }
  delete query.plan
  void router.replace(deploymentLocation('plans', query))
}
function detailAction(path: string, method: string, payload: object, keepSelection = false) {
  void run(async () => {
    const value = await api<Detail>(`/deployments/plans/${detail.value!.id}${path}`, method, payload)
    setDetail(value, keepSelection)
    await loadTab()
  })
}
function complete(planId: number, itemId: number, done: boolean) {
  if (detail.value?.id === planId && planDialog.value?.open) {
    detailAction(`/items/${itemId}`, 'PATCH', { done }, true)
  } else {
    void run(async () => {
      await api(`/deployments/plans/${planId}/items/${itemId}`, 'PATCH', { done })
      await loadTab()
    })
  }
}
function toggleCompletion(event: Event, planId: number, itemId: number, previous: boolean) {
  const input = event.target as HTMLInputElement
  const done = input.checked
  input.checked = previous
  complete(planId, itemId, done)
}
function refreshChecklist() {
  if (!detail.value) return
  const id = detail.value.id
  void run(async () => {
    const path = `/deployments/plans/${id}`
    const latest = await api<Detail>(path)
    setDetail(latest, true)
    if (can('deployments-plans:refresh') && isEditable(latest)) {
      setDetail(await api<Detail>(`${path}/checklist/refresh`, 'POST', { revision: latest.revision }), true)
    }
    await loadTab()
  })
}
function toggleRemoved(item: Item) {
  removedIds.value = removedIds.value.includes(item.id) ? removedIds.value.filter(id => id !== item.id) : [...removedIds.value, item.id]
}
function itemState(item: Item) {
  return removedIds.value.includes(item.id) ? 'removed' : item.done ? 'done' : 'pending'
}
const itemStates = { removed: '本次已移除', done: '已完成', pending: '待检查' }

async function showItemInfo(item: Item, event: MouseEvent) {
  const card = event.currentTarget as HTMLElement
  card.querySelector('button')?.focus({ preventScroll: true })
  activeItem.value = item
  await nextTick()
  const dialog = itemDialog.value
  if (!dialog || dialog.open || !planDialog.value?.open || activeItem.value !== item || !card.isConnected) return
  const origin = card.getBoundingClientRect()
  dialog.showModal()
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const target = dialog.getBoundingClientRect()
  dialog.animate([
    { transform: `translate(${origin.left - target.left}px, ${origin.top - target.top}px) scale(${origin.width / target.width}, ${origin.height / target.height})`, opacity: 0.65 },
    { transform: 'none', opacity: 1 },
  ], { duration: 800, easing: 'cubic-bezier(0.2, 0.75, 0.25, 1)' })
}

async function openOperation(plan: Plan, next: PlanOperation) {
  operation.value = next; actionPlan.value = plan; error.value = ''
  schedule.value = dateInput(plan.scheduled_at); detailContent.value = plan.upgrade_content
  editNumber.value = plan.version.number
  editBranch.value = plan.version.branch ? { name: plan.version.branch, sha: plan.version.sha || '' } : null
  editTag.value = plan.version.tag ? { name: plan.version.tag, sha: plan.version.tag_sha || '' } : null
  outcome.value = ''; actual.value = dateInput(null)
  await nextTick()
  operationDialog.value?.showModal()
}
function saveOperation() {
  void run(async () => {
    const plan = actionPlan.value
    if (!plan) return
    const path = `/deployments/plans/${plan.id}`
    if (operation.value !== 'result') {
      if (editBranchPicker.value?.hasUnselectedText()) throw new Error('请从 GitLab 查询结果中选择分支，或清空分支')
      if (editTagPicker.value?.hasUnselectedText()) throw new Error('请从 GitLab 查询结果中选择标签，或清空标签')
      const refs = { branch: editBranch.value?.name ?? null, sha: editBranch.value?.sha || null,
        tag: editTag.value?.name ?? null, tag_sha: editTag.value?.sha || null }
      if (operation.value === 'history-refs') {
        await api(`${path}/history-refs`, 'PATCH', { revision: plan.revision, ...refs })
      } else {
        const changed = editNumber.value !== plan.version.number || refs.branch !== plan.version.branch
          || refs.sha !== plan.version.sha || refs.tag !== plan.version.tag || refs.tag_sha !== plan.version.tag_sha
        await api(`${path}/schedule`, 'PATCH', { revision: plan.revision, scheduled_at: datePayload(schedule.value), upgrade_content: detailContent.value,
          ...(changed ? { version: { number: editNumber.value, ...refs } } : {}) })
      }
    } else if (outcome.value) {
      try { await api(`${path}/result`, 'POST', { revision: plan.revision, result: outcome.value, actual_at: datePayload(actual.value) }) }
      catch (cause) { await loadTab(); throw cause }
    } else return
    operationDialog.value?.close()
    await loadTab()
    feedback.value = operation.value === 'history-refs' ? '历史记录的 GitLab 引用已更新'
      : operation.value === 'edit' ? '计划已修改' : '发版结果已保存'
  })
}
function deletePlan(plan: Plan) {
  if (!window.confirm(`删除${siteName(plan.site)}的发版计划？已派发的检查任务会收回。随计划登记且未发布、无其他引用的版本将一并清理，GitLab 标签保留。`)) return
  void run(async () => {
    await api(`/deployments/plans/${plan.id}/cancel`, 'POST', { revision: plan.revision })
    await loadTab()
    feedback.value = '发版计划已删除'
  })
}

function deleteMemo(memo: Memo) {
  if (!window.confirm(`删除备忘「${memo.title}」？待执行计划中的相关检查任务会收回。`)) return
  void run(async () => {
    await api(`/deployments/memos/${memo.id}`, 'DELETE')
    await loadTab()
    feedback.value = '备忘已删除'
  })
}

function resetVersion() {
  branch.value = null; tag.value = null; number.value = ''
}
function openConfig() {
  projectId.value = configured.value[0]?.id ?? null
  configDialog.value?.showModal()
  loadConfig()
}
function loadConfig() {
  mergeSource.value = mergeTarget.value = null
  repositoryFeedback.value = ''
  repositoryKey.value++
  return run(async () => {
    const data = await api<{ source: GitLabRef | null; target: GitLabRef | null }>(`/deployments/projects/${projectId.value}/release-config`)
    mergeSource.value = data.source
    mergeTarget.value = data.target
  })
}
function saveConfig() {
  return run(async () => {
    await api(`/deployments/projects/${projectId.value}/release-config`, 'PUT', {
      source: mergeSource.value?.name, target: mergeTarget.value?.name,
    })
    configDialog.value?.close()
    feedback.value = '发版配置已保存'
  })
}
function startBranch(name: string, source: boolean) {
  pendingBranch.value = name
  creatingSource.value = source
  baseBranch.value = null
  error.value = ''
  branchDialog.value?.showModal()
}
function createBranch() {
  return run(async () => {
    const result = await api<GitLabRef>(`/deployments/projects/${projectId.value}/branches`, 'POST', {
      name: pendingBranch.value, branch: baseBranch.value?.name, sha: baseBranch.value?.sha,
    })
    if (creatingSource.value) mergeSource.value = result
    else mergeTarget.value = result
    branchDialog.value?.close()
  })
}
async function mergeBranches() {
  const source = mergeSource.value, target = mergeTarget.value
  if (!projectId.value || !source || !target || source.name === target.name || busy.value) return
  if (!window.confirm(`将 ${source.name} 合并到 ${target.name}，合并成功后立即更新 GitLab 目标分支。继续吗？`)) return
  repositoryFeedback.value = ''
  await run(async () => {
    const result = await api<{ iid: number }>(`/deployments/projects/${projectId.value}/merge`, 'POST', {
      source: source.name, source_sha: source.sha, target: target.name,
    })
    repositoryFeedback.value = `已合并 ${source.name} → ${target.name}（GitLab !${result.iid}）`
  })
}
async function loadVersions(selectId?: number) {
  versions.value = []
  versionId.value = null
  resetVersion()
  if (!projectId.value) return
  if (mode.value === 'plan') {
    versions.value = await api<Version[]>(`/deployments/projects/${projectId.value}/versions?published_only=true`)
    return
  }
  if (mode.value === 'memo') {
    archiveOptions.value = []
    versionId.value = archived.value?.id ?? null
    archiveOptions.value = await api<typeof archiveOptions.value>(`/deployments/projects/${projectId.value}/archive-versions`)
    return
  }
  versions.value = await api<Version[]>(`/deployments/projects/${projectId.value}/versions`)
  versionId.value = selectId ?? versions.value[0]?.id ?? null
  newVersion.value = !versions.value.length
}
function changeProject() {
  sites.value = (mode.value !== 'baseline' || project.value?.sites.length === 1) ? [...(project.value?.sites || [])] : []
  void run(() => loadVersions())
}
function openForm(next: FormMode, memo?: Memo) {
  mode.value = next; editingMemo.value = memo?.id ?? null
  archived.value = memo?.version ?? null
  projectId.value = next === 'plan' ? null : memo?.project_id ?? configured.value[0]?.id ?? null
  title.value = memo?.title || ''; notes.value = memo?.notes || ''
  keptAttachments.value = [...(memo?.attachments ?? [])]
  removedAttachmentIds.value = []
  pendingAttachments.value = []
  attachmentError.value = ''
  draggingFiles.value = false
  sites.value = memo ? memo.targets.map(item => item.site)
    : (next === 'memo' || project.value?.sites.length === 1) ? [...(project.value?.sites || [])] : []
  timestamp.value = next === 'plan' ? dateInput(null) : ''; upgradeContent.value = ''
  versions.value = []; versionId.value = null; newVersion.value = next === 'plan'; resetVersion()
  editor.value?.showModal()
  void run(async () => {
    if (next !== 'memo') await loadOverview()
    await loadVersions()
  })
}
function memoAttachmentUrl(memoId: number, attachmentId: number) {
  return `${import.meta.env.BASE_URL}api/deployments/memos/${memoId}/attachments/${attachmentId}`
}
function addMemoFiles(files: FileList | null) {
  if (busy.value || !files?.length) return
  const nextFiles = [...pendingAttachments.value, ...Array.from(files)]
  if ([...keptAttachments.value, ...nextFiles].reduce((total, file) => total + file.size, 0) > attachmentBytesLimit) {
    attachmentError.value = '附件总大小不能超过 100 MB，本次选择未添加。'
    return
  }
  pendingAttachments.value = nextFiles
  attachmentError.value = ''
}
function selectMemoFiles(event: Event) {
  const input = event.target as HTMLInputElement
  addMemoFiles(input.files)
  input.value = ''
}
function dropMemoFiles(event: DragEvent) {
  draggingFiles.value = false
  addMemoFiles(event.dataTransfer?.files ?? null)
}
function removeMemoAttachment(file: MemoAttachment) {
  keptAttachments.value = keptAttachments.value.filter(item => item.id !== file.id)
  removedAttachmentIds.value.push(file.id)
  attachmentError.value = ''
}
function encodeMemoFile(file: File) {
  return new Promise<{ name: string; content: string }>((resolve, reject) => {
    // 由浏览器编码文件，避免在主线程逐字节拼接大文件。
    const reader = new FileReader()
    reader.onload = () => {
      const dataUrl = String(reader.result)
      resolve({ name: file.name, content: dataUrl.slice(dataUrl.indexOf(',') + 1) })
    }
    reader.onerror = () => reject(new Error(`读取附件「${file.name}」失败，请重新选择。`))
    reader.readAsDataURL(file)
  })
}
function newVersionPayload() {
  if (branchPicker.value?.hasUnselectedText()) throw new Error('请从 GitLab 查询结果中选择分支，或清空分支')
  if (tagPicker.value?.hasUnselectedText()) throw new Error('请从 GitLab 查询结果中选择标签，或清空标签')
  return { number: number.value || undefined, branch: branch.value?.name ?? null, sha: branch.value?.sha ?? null,
    tag: tag.value?.name ?? null, tag_sha: tag.value?.sha ?? null }
}
async function fetchCommitMessages() {
  await run(async () => {
    const path = `/deployments/projects/${projectId.value}/commit-messages`
    const config = await api<{ source: GitLabRef | null; target: GitLabRef | null }>(`/deployments/projects/${projectId.value}/release-config`)
    if (!config.source || !config.target) {
      window.alert('该项目尚未配置有效的开发分支和发版分支，请先完成发版配置。')
      return
    }
    // 提交记录取自开发分支，保存时由后端重新读取配置。
    branch.value = config.source
    const selection = newVersion.value ? { version: newVersionPayload() } : { version_id: versionId.value }
    let result = await api<CommitMessages>(path, 'POST', selection)
    if ('requires_recent_confirmation' in result) {
      if (!editor.value?.open || !window.confirm('没有可供比较的上一发版版本，将获取所选分支或标签最近 2 周的提交备注。是否继续？')) return
      result = await api<CommitMessages>(path, 'POST', { ...selection, allow_recent: true })
    }
    if (!editor.value?.open || !('messages' in result)) return
    if (!result.messages.length) throw new Error('所选范围内没有 GitLab 提交记录')
    if (upgradeContent.value && !window.confirm('将用获取的提交备注替换现有升级内容。是否继续？')) return
    upgradeContent.value = result.messages.join('\n\n')
  })
}
async function saveForm() {
  if (mode.value === 'memo' && memoNotesTooLong.value) return
  await run(async () => {
    if (archived.value && editingMemo.value) {
      await api(`/deployments/memos/${editingMemo.value}/archive`, 'PATCH', { version_id: versionId.value })
      editor.value?.close()
      await loadMemos()
      feedback.value = '归档版本号已更新'
      return
    }
    const targetSites = project.value?.level === 'national' ? project.value.sites : sites.value
    if (!projectId.value || !targetSites.length) throw new Error('请至少选择一个适用机房')
    const payload = { project_id: projectId.value, sites: targetSites }
    if (mode.value === 'memo') {
      const root = '/deployments/memos'
      const attachments = []
      for (const file of pendingAttachments.value) attachments.push(await encodeMemoFile(file))
      await api(editingMemo.value ? `${root}/${editingMemo.value}` : root, editingMemo.value ? 'PUT' : 'POST',
        { ...payload, version_id: versionId.value, title: title.value, notes: notes.value, attachments, remove_attachment_ids: removedAttachmentIds.value })
      if (!editingMemo.value) memoList.value.page = 1
      await showSection('memos')
      feedback.value = '备忘已保存'
    } else {
      const baseline = mode.value === 'baseline'
      if (baseline && newVersion.value) {
        const saved = await api<Version>(`/deployments/projects/${projectId.value}/baseline-versions`,
          'POST', newVersionPayload())
        versions.value.unshift(saved); versionId.value = saved.id; newVersion.value = false
      }
      if (!newVersion.value && !versionId.value) throw new Error('请选择版本')
      const selection = publishedVersion.value ? { version_id: publishedVersion.value.id }
        : baseline ? { version_id: versionId.value } : { version: { number: number.value } }
      const rows = await api<Plan[]>(`/deployments/${baseline ? 'baselines' : 'plans'}`, 'POST', {
        ...payload, ...selection, ...(baseline ? { deployed_at: datePayload(timestamp.value) }
          : { scheduled_at: datePayload(timestamp.value), upgrade_content: publishedVersion.value ? undefined : upgradeContent.value }),
      }).catch(cause => {
        if (!baseline) window.alert(cause.message)
        throw cause
      })
      await showSection('plans', baseline ? { history: 'true', project_id: projectId.value } : undefined)
      feedback.value = baseline ? `已补录 ${rows.length} 个机房的基线` : `已生成 ${rows.length} 条发版计划`
    }
    editor.value?.close()
  })
}
</script>

<template>
  <Teleport v-if="tab !== 'overview'" defer to="#deployment-page-actions">
    <template v-if="tab === 'memos'">
      <button v-if="!readOnlyMemos && can('deployments-memos:create')"  type="button" class="primary-button" :disabled="busy || !configured.length" @click="openForm('memo')">新增备忘</button>
    </template>
    <template v-else>
      <button type="button" class="primary-button" :disabled="busy || !configured.length" v-if="can('deployments-plans:create')" @click="openForm('plan')">新增发版计划</button>
      <button v-if="tab === 'plans' && can('deployments-overview:config')" type="button" class="secondary-button" :disabled="busy || !configured.length" @click="openConfig">发版配置</button>
      <button type="button" class="secondary-button" :disabled="busy || !configured.length" v-if="can('deployments-overview:version')" @click="openForm('baseline')">补录部署基线</button>
    </template>
  </Teleport>
  <section class="panel deployment" :class="{ 'deployment-overview': tab === 'overview' || tab === 'memos' }">
    <p v-if="error" class="review-error" role="alert">{{ error }}</p>
    <p v-if="feedback" role="status">{{ feedback }}</p>

    <template v-if="tab === 'overview'">
      <div class="release-toolbar">
        <label>部署级别<select v-model="overviewLevel"><option value="regional">路局级</option><option value="national">国铁级</option></select></label>
        <label v-if="overviewLevel === 'regional'">铁路局<select v-model="overviewSite"><option value="">全部铁路局</option><option v-for="[id, name] in siteEntries.slice(1)" :key="id" :value="id">{{ name }}</option></select></label>
        <label>部署网络<select v-model="overviewNetwork"><option value="">全部网络</option><option v-for="(name, id) in overview.networks" :key="id" :value="id">{{ name }}</option></select></label>
        <label>项目搜索<input v-model="projectSearch" type="search" placeholder="项目名称" /></label>
      </div>
      <div v-if="overviewProjects.length" class="release-table release-matrix" tabindex="0" aria-label="项目与机房部署总览">
        <table>
          <thead><tr><th scope="col">部署机房</th><th v-for="entry in overviewProjects" :key="entry.id" scope="col">{{ entry.name }}<small>{{ networkName(entry.network) }}</small></th></tr></thead>
          <tbody>
            <tr v-for="[site, name] in siteRows" :key="site">
              <th scope="row">{{ name }}</th>
              <td v-for="entry in overviewProjects" :key="entry.id">
                <template v-if="target(entry, site)?.current">
                  <button type="button" class="release-link release-version" @click="showHistory(entry.id, site)">{{ target(entry, site)?.current?.version.number }}</button>
                  <small>{{ dateText(target(entry, site)!.current!.deployed_at) }}</small>
                  <a v-if="target(entry, site)?.current?.version.branch" :href="target(entry, site)?.current?.version.branch_url || undefined" target="_blank" rel="noopener noreferrer">{{ target(entry, site)?.current?.version.branch }}</a>
                  <small v-if="target(entry, site)?.current?.version.tag">
                    标签 <a :href="target(entry, site)?.current?.version.tag_url || undefined" target="_blank" rel="noopener noreferrer">{{ target(entry, site)?.current?.version.tag }}</a>
                  </small>
                </template>
                <span v-else class="release-muted">未登记</span>
                <button v-if="target(entry, site)?.planned" class="release-upcoming" @click="openDetail(target(entry, site)!.planned!.id)">
                  计划 {{ target(entry, site)?.planned?.version.number }}<small>{{ dateText(target(entry, site)!.planned!.scheduled_at) }}</small>
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="empty">没有符合筛选条件的部署项目</p>
      <details v-if="pendingProjects.length" class="release-unconfigured">
        <summary>{{ pendingProjects.length }} 个项目待配置</summary>
        <p>{{ pendingProjects.map(item => item.name).join('、') }}</p>
        <RouterLink v-if="can('review-config:view')" to="/review-config">前往审查配置</RouterLink>
      </details>
    </template>

    <template v-else-if="tab === 'plans'">
      <form class="release-toolbar" @submit.prevent="searchPlans">
        <fieldset class="release-scope">
          <legend>计划范围</legend>
          <label><input v-model="planScopes" type="checkbox" value="open" :disabled="busy" @change="searchPlans" />待执行</label>
          <label><input v-model="planScopes" type="checkbox" value="history" :disabled="busy" @change="searchPlans" />发版历史</label>
        </fieldset>
        <label>项目<select v-model="planFilters.project_id" :disabled="busy" @change="searchPlans"><option value="">全部项目</option><option v-for="[id, name] in planProjects" :key="id" :value="String(id)">{{ name }}</option></select></label>
        <label>机房<select v-model="planFilters.site" :disabled="busy" @change="searchPlans"><option value="">全部机房</option><option v-for="[id, name] in siteEntries" :key="id" :value="id">{{ name }}</option></select></label>
        <label>网络<select v-model="planFilters.network" :disabled="busy" @change="searchPlans"><option value="">全部网络</option><option v-for="(name, id) in overview.networks" :key="id" :value="id">{{ name }}</option></select></label>
        <label>发版状态<select v-model="planFilters.status" :disabled="busy" @change="searchPlans"><option value="">全部状态</option><option v-for="state in planStatuses" :key="state" :value="state">{{ states[state] }}</option></select></label>
        <label>版本号<input v-model.trim="planFilters.version" type="search" placeholder="支持模糊搜索" @input="schedulePlanSearch" /></label>
        <label>起始日期<input v-model="planFilters.start" type="date" :max="planFilters.end || undefined" :disabled="busy" @change="searchPlans" /></label>
        <label>截止日期<input v-model="planFilters.end" type="date" :min="planFilters.start || undefined" :disabled="busy" @change="searchPlans" /></label>
      </form>
      <div class="release-table" tabindex="0" aria-label="发版计划">
        <table>
          <thead><tr><th scope="col">项目</th><th scope="col">部署位置</th><th scope="col">目标版本</th><th scope="col">GitLab 分支</th><th scope="col">GitLab 标签</th>
            <th scope="col">计划 / 实际日期</th><th scope="col">升级内容</th><th scope="col">发版状态</th><th scope="col">操作</th></tr></thead>
          <tbody>
            <tr v-for="row in planList.items" :key="row.id">
              <th scope="row">{{ row.project_name }}</th>
              <td>{{ siteName(row.site) }}<small>{{ networkName(row.network) }}</small></td>
              <td>{{ row.version.number }}<small v-if="row.from_version">从 {{ row.from_version.number }} 升级</small></td>
              <td><a v-if="row.version.branch" :href="row.version.branch_url || undefined" target="_blank" rel="noopener noreferrer">{{ row.version.branch }}</a><span v-else class="release-muted">—</span></td>
              <td><a v-if="row.version.tag" :href="row.version.tag_url || undefined" target="_blank" rel="noopener noreferrer">{{ row.version.tag }}</a><span v-else class="release-muted">—</span></td>
              <td>{{ dateText(isEditable(row) ? row.scheduled_at : row.rolled_back_at || row.deployed_at) }}</td>
              <td><div class="release-upgrade-cell">
                <button v-if="row.upgrade_content" type="button" class="mini-button release-action-icon"
                  title="复制升级内容" :aria-label="copiedId === row.id ? '已复制' : '复制升级内容'"
                  @click="copyUpgrade(row.id, row.upgrade_content)">
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path v-if="copiedId === row.id" d="m4 12 5 5 11-11" />
                    <g v-else><rect x="8" y="8" width="13" height="13" rx="2" /><path d="M15 5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2" /></g>
                  </svg>
                </button>
                <span class="release-upgrade-summary" :title="row.upgrade_content || undefined">{{ row.upgrade_content || '—' }}</span>
              </div></td>
              <td>{{ states[row.status] }}</td>
              <td><div class="release-row-actions">
                <template v-if="isEditable(row)">
                  <button type="button" class="mini-button release-action-icon" title="修改" aria-label="修改" :disabled="busy" v-if="can('deployments-plans:schedule')" @click="openOperation(row, 'edit')">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4-.8L20 7l-4-4L4.8 15z" /></svg>
                  </button>
                  <button type="button" class="mini-button release-action-icon danger" title="删除" aria-label="删除" :disabled="busy" v-if="can('deployments-plans:cancel')" @click="deletePlan(row)">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5" /></svg>
                  </button>
                </template>
                <button v-else-if="can('deployments-plans:refs')"  type="button" class="mini-button release-action-icon" title="修改 GitLab 分支和标签"
                  aria-label="修改 GitLab 分支和标签" :disabled="busy" @click="openOperation(row, 'history-refs')">
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5 4 4M4 20l4-.8L20 7l-4-4L4.8 15z" /></svg>
                </button>
                <span v-if="row.status !== 'baseline'" class="release-check-trigger" :title="row.checklist_count === 0 ? '无需检查' : undefined"
                  :tabindex="row.checklist_count === 0 ? 0 : undefined">
                  <button type="button" class="mini-button" :disabled="busy || row.checklist_count === 0" @click="openDetail(row.id)">备忘检查</button>
                </span>
                <button v-if="can('deployments-plans:confirm') && isEditable(row)"  type="button" class="mini-button release-confirm-button" :disabled="busy || !row.can_confirm"
                  :title="row.can_confirm ? undefined : '先完成清单中的所有保留项'" @click="openOperation(row, 'result')">确认发版</button>
                <span v-if="row.status === 'baseline' && !admin" class="release-muted">—</span>
              </div></td>
            </tr>
            <tr v-if="!planList.items.length"><td colspan="9" class="empty">暂无符合条件的发版计划</td></tr>
          </tbody>
        </table>
      </div>
      <nav class="meeting-pagination release-pagination" aria-label="发版计划分页">
        <span>共 {{ planList.total }} 条 · 第 {{ planList.page }} / {{ pageCount }} 页</span>
        <button type="button" class="mini-button" :disabled="busy || planList.page <= 1" @click="goToPlanPage(planList.page - 1)">上一页</button>
        <button type="button" class="mini-button" :disabled="busy || planList.page >= pageCount" @click="goToPlanPage(planList.page + 1)">下一页</button>
      </nav>
    </template>

    <template v-else>
      <form class="release-toolbar" @submit.prevent="searchMemos()">
        <label>项目名称<select v-model="memoProject" :disabled="busy">
          <option value="">全部项目</option><option v-for="[id, name] in planProjects" :key="id" :value="String(id)">{{ name }}</option>
        </select></label>
        <label>归档版本号<input v-model.trim="memoVersion" type="search" placeholder="输入版本号" :disabled="busy" /></label>
        <label>备忘状态<select v-model="memoStatus" :disabled="busy" @change="searchMemos()"><option value="pending">未完成</option><option value="done">已完成</option><option value="all">全部</option></select></label>
        <button type="submit" class="primary-button" :disabled="busy">查询</button>
        <button type="button" class="secondary-button" :disabled="busy" @click="searchMemos(true)">重置</button>
      </form>
      <div ref="memoRows" class="release-table memo-rows" tabindex="0" aria-label="发版备忘列表">
        <table>
          <colgroup>
            <col /><col style="width: 16rem" /><col style="width: 10rem" /><col style="width: 9rem" />
            <col span="2" style="width: 6.5rem" /><col style="width: 6rem" /><col style="width: 7rem" /><col style="width: 9rem" />
          </colgroup>
          <thead><tr>
            <th v-for="label in ['任务名称', '备注', '部署位置+网络类型', '所属项目', '新增时间', '修改时间', '归档版本', '发版进度', '操作']" :key="label" scope="col">{{ label }}</th>
          </tr></thead>
          <tbody>
            <tr v-for="memo in memoList.items" :key="memo.id">
              <td><strong class="memo-cut" :title="memo.title">{{ memo.title }}</strong></td>
              <td>
                <span class="memo-cut">{{ shortNotes(memo.notes) || '—' }}</span>
                <button v-if="shortNotes(memo.notes) !== memo.notes || memo.attachments.length || memo.notes.includes('\n')"
                  type="button" class="release-link" aria-haspopup="dialog" @click="showMemo(memo, 'notes')">查看更多<span v-if="memo.attachments.length">（附件 {{ memo.attachments.length }}）</span></button>
              </td>
              <td><span class="memo-cut" :title="locationText(memo)">{{ locationText(memo) }}</span><small>{{ networkName(memo.network) }}</small></td>
              <td><span class="memo-cut" :title="projectName(memo.project_id)">{{ projectName(memo.project_id) }}</span></td>
              <td v-for="field in (['created_at', 'updated_at'] as const)" :key="field">
                <time v-if="memo[field]" :datetime="memo[field]">{{ dateText(memo[field]) }}<small>{{ memoTime.format(new Date(memo[field])) }}</small></time>
                <span v-else>—</span>
              </td>
              <td><span class="memo-cut" :title="memo.version?.number">{{ memo.version?.number || '—' }}</span></td>
              <td><button type="button" class="mini-button" aria-haspopup="dialog" :aria-label="`发版进度 ${memo.title}`"
                @click="showMemo(memo, 'progress')">{{ doneCount(memo) }}/{{ memo.targets.length }}</button></td>
              <!-- 备忘附件仍可通过备注详情下载 -->
              <td>
                <button type="button" class="mini-button" :disabled="readOnlyMemos || busy || !configured.some(p => p.id === memo.project_id && p.network === memo.network)" v-if="can('deployments-memos:update')" @click="openForm('memo', memo)">编辑</button>
                <button type="button" class="mini-button danger" :disabled="readOnlyMemos || busy" v-if="can('deployments-memos:delete')" @click="deleteMemo(memo)">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!memoList.items.length" class="empty">暂无符合条件的备忘</p>
      </div>
      <nav class="meeting-pagination release-pagination" aria-label="发版备忘分页">
        <span>共 {{ memoList.total }} 条 · 第 {{ memoList.page }} / {{ memoPages }} 页</span>
        <button type="button" class="mini-button" :disabled="busy || memoList.page <= 1" @click="run(() => loadMemos(memoList.page - 1))">上一页</button>
        <button type="button" class="mini-button" :disabled="busy || memoList.page >= memoPages" @click="run(() => loadMemos(memoList.page + 1))">下一页</button>
      </nav>
    </template>
  </section>

  <dialog ref="memoDialog" class="review-dialog summary-dialog release-dialog" aria-labelledby="memo-detail-title" @close="selectedMemo = null">
    <header class="release-dialog-header">
      <h2 id="memo-detail-title">{{ memoTitles[memoView] }}</h2>
      <button class="mini-button" type="button" @click="memoDialog?.close()">关闭</button>
    </header>
    <template v-if="selectedMemo">
      <h3>{{ selectedMemo.title }}</h3>
      <div v-if="memoView === 'notes'" :key="memoView" class="memo-scroll" tabindex="0">
        <p class="release-notes">{{ selectedMemo.notes || '暂无备注' }}</p>
        <ul v-if="selectedMemo.attachments.length" class="release-attachments" aria-label="备忘附件">
          <li v-for="file in selectedMemo.attachments" :key="file.id"><a :href="memoAttachmentUrl(selectedMemo.id, file.id)" :download="file.name">{{ file.name }}</a></li>
        </ul>
      </div>
      <template v-else>
        <p>{{ projectName(selectedMemo.project_id) }} · {{ networkName(selectedMemo.network) }} · 已完成 {{ doneCount(selectedMemo) }}/{{ selectedMemo.targets.length }}</p>
        <p v-if="error" role="alert" class="review-error">{{ error }}</p>
        <div class="release-table memo-scroll">
          <table>
            <thead><tr><th>部署位置</th><th>目标版本</th><th>发版状态</th><th>计划时间</th><th>实际发版时间</th><th>检查完成</th></tr></thead>
            <tbody>
              <tr v-for="item in selectedMemo.targets" :key="item.site">
                <td>{{ siteName(item.site) }}</td>
                <td>{{ item.version || '—' }}</td>
                <td>{{ item.baseline_covered ? '已由基线覆盖' : item.status === 'succeeded' ? '已发布' : item.plan_id ? '待发布' : '待纳入清单' }}</td>
                <td>{{ item.scheduled_at ? dateText(item.scheduled_at) : '—' }}</td>
                <td>{{ item.deployed_at ? dateText(item.deployed_at) : '—' }}</td>
                <td><input type="checkbox" :aria-label="`${siteName(item.site)}检查完成`" :checked="item.done"
                  :disabled="busy || readOnlyMemos || !item.can_complete"
                  @change="item.plan_id && item.item_id && toggleCompletion($event, item.plan_id, item.item_id, item.done)" /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </template>
  </dialog>

  <dialog ref="configDialog" class="review-dialog summary-dialog release-dialog" aria-label="发版配置" @cancel="busy && $event.preventDefault()">
    <form class="stack-form" @submit.prevent="saveConfig">
      <h2>发版配置</h2>
      <label>项目<select v-model="projectId" :disabled="busy" @change="loadConfig">
        <option v-for="item in configured" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <div v-if="projectId" :key="repositoryKey" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr)) auto;gap:12px;align-items:end">
        <GitLabRefPicker v-model="mergeSource" :project-id="projectId" kind="branches" label="开发分支" :disabled="busy" :creatable="can('deployments-overview:branch')" @create="startBranch($event, true)" />
        <GitLabRefPicker v-model="mergeTarget" :project-id="projectId" kind="branches" label="发版分支" :disabled="busy" :creatable="can('deployments-overview:branch')" @create="startBranch($event, false)" />
        <span title="代码合并方向是从“开发分支”合并到“发版分支”。"><button type="button" class="secondary-button" :disabled="busy || !mergeSource || !mergeTarget || mergeSource.name === mergeTarget.name" v-if="can('deployments-overview:merge')" @click="mergeBranches">合并</button></span>
      </div>
      <p v-if="repositoryFeedback" role="status">{{ repositoryFeedback }}</p>
      <p v-if="error" role="alert" class="review-error">{{ error }}</p>
      <footer><button type="button" class="secondary-button" :disabled="busy" @click="configDialog?.close()">取消</button>
        <button class="primary-button" :disabled="busy || !mergeSource || !mergeTarget">保存</button></footer>
    </form>
    <dialog ref="branchDialog" aria-label="新增分支" class="review-dialog release-dialog" @cancel="busy && $event.preventDefault()" @close="creatingSource = null; error = ''">
      <form class="stack-form" @submit.prevent="createBranch">
        <h2>新增分支</h2>
        <label>新分支名称<input v-model.trim="pendingBranch" required maxlength="255" autocomplete="off" :disabled="busy" /></label>
        <GitLabRefPicker v-if="projectId && creatingSource !== null" v-model="baseBranch" :project-id="projectId" kind="branches" label="基于分支" :disabled="busy" />
        <p v-if="error" role="alert" class="review-error">{{ error }}</p>
        <footer><button type="button" class="secondary-button" :disabled="busy" @click="branchDialog?.close()">取消</button>
          <button class="primary-button" :disabled="busy || !pendingBranch || !baseBranch">确定</button></footer>
      </form>
    </dialog>
  </dialog>

  <dialog ref="editor" class="review-dialog summary-dialog release-dialog" aria-labelledby="release-editor-title" @cancel="busy && $event.preventDefault()">
    <form class="stack-form" @submit.prevent="saveForm">
      <h2 id="release-editor-title">{{ formTitle }}</h2>
      <label>项目<select v-model="projectId" required :disabled="busy || editingMemo !== null" @change="changeProject">
        <option :value="null" disabled>请选择项目</option><option v-for="item in configured" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <p v-if="project">{{ project.level === 'national' ? '国铁级' : '路局级' }} · {{ networkName(project.network) }}</p>

      <fieldset v-if="!archived && project && project.level !== 'national'" class="release-fieldset">
        <legend>部署机房</legend>
        <p v-if="mode === 'plan'">默认全选，将为选中的 {{ sites.length }} 个机房分别生成计划。</p>
        <div v-if="project.sites.length > 1" class="release-choice-actions">
          <button type="button" class="mini-button" :disabled="busy" @click="sites = [...project.sites]">全选</button>
          <button type="button" class="mini-button" :disabled="busy" @click="sites = []">清空</button>
        </div>
        <div class="release-targets">
          <label v-for="site in project.sites" :key="site">
            <input v-model="sites" type="checkbox" :value="site" :disabled="busy" />
            <span>{{ siteName(site) }}</span>
            <span v-if="mode !== 'memo'" class="release-site-version" :class="{ 'release-site-version-empty': !target(project, site)?.current }">{{ target(project, site)?.current?.version.number || '未部署' }}</span>
          </label>
        </div>
      </fieldset>
      <template v-if="mode === 'memo'">
        <p v-if="archived">{{ title }} · 当前归档版本号 {{ archived.number }}</p>
        <template v-if="!archived">
        <label>任务名称<input v-model.trim="title" required maxlength="180" /></label>
        <label>备注<textarea v-model="notes" rows="4" :disabled="busy" :aria-invalid="memoNotesTooLong"
          aria-describedby="release-memo-notes-count" placeholder="记录配置修改、SQL 执行或其他上线操作" /></label>
        <p id="release-memo-notes-count" :class="memoNotesTooLong ? 'review-error' : 'release-muted'" aria-live="polite">
          {{ memoNotesLength }} / {{ memoNotesLimit }} 字符<span v-if="memoNotesTooLong">，已超出 {{ memoNotesLength - memoNotesLimit }} 个字符，请缩短后保存。</span>
        </p>
        <fieldset class="release-fieldset">
          <legend>附件</legend>
          <div class="release-dropzone" :class="{ 'release-dropzone-active': draggingFiles }"
            @dragover.prevent="draggingFiles = !busy && ($event.dataTransfer?.types.includes('Files') ?? false)"
            @dragleave="draggingFiles = false" @drop.prevent="dropMemoFiles">
            <p id="release-memo-file-help">点击选择或拖拽文件到此处。文件总大小不超过 100 MB。</p>
            <input type="file" multiple aria-label="选择备忘附件" aria-describedby="release-memo-file-help"
              :disabled="busy" @change="selectMemoFiles" />
          </div>
          <p v-if="attachmentError" class="review-error" role="alert">{{ attachmentError }}</p>
          <ul v-if="keptAttachments.length || pendingAttachments.length" class="release-attachments">
            <li v-for="file in keptAttachments" :key="file.id">
              <span>{{ file.name }}</span>
              <button type="button" class="mini-button" :disabled="busy" :aria-label="`移除附件 ${file.name}`"
                @click="removeMemoAttachment(file)">移除</button>
            </li>
            <li v-for="(file, index) in pendingAttachments" :key="`pending-${index}`">
              <span>{{ file.name }}</span>
              <button type="button" class="mini-button" :disabled="busy" :aria-label="`移除附件 ${file.name}`"
                @click="pendingAttachments.splice(index, 1); attachmentError = ''">移除</button>
            </li>
          </ul>
        </fieldset>
        </template>
        <label>归档版本号<select v-model="versionId" :disabled="busy">
          <option :value="null">留空</option>
          <option v-if="archived && !archiveOptions.some(v => v.id === archived?.id)" :value="archived.id" disabled>{{ archived.number }}（已不可选）</option>
          <option v-for="v in archiveOptions" :key="v.id" :value="v.id">{{ v.number }}</option>
        </select></label>
        <p class="archive-tip">若无特殊需要，请留空。系统在发版时自动归档至目标版本。</p>
      </template>
      <template v-else>
        <div v-if="mode === 'baseline' && versions.length" class="release-choice-actions">
          <button type="button" class="mini-button" :aria-pressed="!newVersion" :disabled="busy" @click="newVersion = false">使用已有版本</button>
          <button type="button" class="mini-button" :aria-pressed="newVersion" :disabled="busy" @click="newVersion = true">登记新版本</button>
        </div>
        <div class="release-form-row">
          <label v-if="mode === 'plan'">版本号<input list="published-versions" autocomplete="off" :value="number" @input="inputPlanNumber" type="text" placeholder="x.x.x（每段为正整数）" :pattern="planNumberPattern.source" title="请输入三段正整数，例如 1.2.3" required maxlength="40" :disabled="busy" /></label>
          <label v-else-if="newVersion">版本号<input autocomplete="off" v-model.trim="number" type="text" placeholder="x.x.x" pattern="(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)" required maxlength="40" :disabled="busy" /></label>
          <label v-else>版本号<select v-model="versionId" required :disabled="busy"><option :value="null" disabled>请选择版本</option><option v-for="item in versions" :key="item.id" :value="item.id">{{ [item.number, item.branch, item.tag].filter(Boolean).join(' · ') }}</option></select></label>
          <label>{{ mode === 'plan' ? '计划日期（北京时间）' : '实际上线日期（北京时间，选填）' }}
            <input v-model="timestamp" type="date" :required="mode === 'plan'" />
          </label>
        </div>
        <datalist v-if="mode === 'plan'" id="published-versions">
          <option v-for="item in planVersions" :key="item.id" :value="item.number" />
        </datalist>
        <label v-if="mode === 'plan'">GitLab 标签<input :value="publishedVersion ? (publishedVersion.tag || '无标签') : number ? 'v' + number : ''" placeholder="v{x.x.x}" readonly /></label>
        <div v-else-if="newVersion && projectId" class="release-form-row">
          <GitLabRefPicker :key="`branch-${projectId}`" ref="branchPicker" v-model="branch" :project-id="projectId" kind="branches" :disabled="busy" />
          <GitLabRefPicker :key="`tag-${projectId}`" ref="tagPicker" v-model="tag" :project-id="projectId" kind="tags" :disabled="busy" />
        </div>
        <p v-if="publishedVersion">保存时将按各机房当前版本自动汇总至 {{ publishedVersion.number }} 的升级内容。</p>
        <label v-else-if="mode === 'plan'">升级内容<textarea v-model="upgradeContent" rows="4" wrap="soft" /></label>
      </template>
      <p v-if="error" class="review-error" role="alert">{{ error }}</p>
      <div class="top-actions">
        <button v-if="mode === 'plan' && !publishedVersion" type="button" class="secondary-button" :disabled="busy || !projectId" @click="fetchCommitMessages">获取提交记录</button>
        <button type="button" class="secondary-button" :disabled="busy" @click="editor?.close()">关闭</button>
        <button class="primary-button" :disabled="busy || !projectId || (mode === 'memo' && memoNotesTooLong)">保存</button>
      </div>
    </form>
  </dialog>

  <dialog ref="planDialog" class="review-dialog summary-dialog release-dialog release-check-dialog" aria-labelledby="release-detail-title" @close="closeDetail">
    <section v-if="detail" class="stack-form">
      <header class="release-dialog-header"><h2 id="release-detail-title">备忘检查清单</h2><button type="button" class="mini-button release-dialog-close" aria-label="关闭" @click="planDialog?.close()">×</button></header>
      <div class="release-check-summary"><p>{{ detail.project_name }} · {{ siteName(detail.site) }} · {{ detail.version.number }}</p><strong>{{ kept.filter(item => item.done).length }} / {{ kept.length }} 已完成</strong></div>
      <p v-if="!detail.items.length" class="release-muted">此机房暂无适用的发版备忘</p>
      <div v-else class="release-check-grid">
        <article v-for="item in detail.items" :key="item.id" class="release-check" :class="`release-check-${itemState(item)}`"
          @click="showItemInfo(item, $event)">
          <span class="release-check-state" :aria-label="itemStates[itemState(item)]" role="img">{{ { removed: '⊘', done: '✓', pending: '◷' }[itemState(item)] }}</span>
          <button type="button" class="release-check-copy" aria-haspopup="dialog">
            <span class="release-check-meta">
              <small class="release-check-author">{{ item.author }}</small>
              <small class="release-check-status">{{ itemStates[itemState(item)] }}</small>
              <small class="release-check-dispatch">{{ item.dispatched ? '已派发' : '未派发' }}</small>
            </span>
            <strong class="release-check-title">{{ item.title }}</strong>
          </button>
          <div v-if="editable" class="release-check-actions">
            <button v-if="can('deployments-plans:complete') && item.can_complete"  type="button" class="mini-button" :disabled="busy || !item.can_complete || !item.dispatched || itemState(item) === 'removed'"
              @click.stop="complete(detail.id, item.id, !item.done)">{{ item.done ? '标记为未完成' : '标记已完成' }}</button>
            <button v-if="can('deployments-plans:checklist')" type="button" class="mini-button" :disabled="busy" @click.stop="toggleRemoved(item)">{{ itemState(item) === 'removed' ? '取消移除' : '本次移除' }}</button>
          </div>
        </article>
      </div>
      <p v-if="error" class="review-error" role="alert">{{ error }}</p>
      <div class="top-actions">
        <button type="button" class="secondary-button" :disabled="busy" @click="refreshChecklist">刷新</button>
        <button v-if="can('deployments-plans:checklist') && editable"  type="button" class="primary-button" :disabled="busy || (detail.status === 'ready' && !checklistChanged && kept.every(item => item.dispatched))"
          @click="detailAction('/checklist', 'PUT', { revision: detail.revision, removed_ids: removedIds })">确认清单并派发</button>
      </div>
    </section>
    <dialog ref="itemDialog" class="review-dialog release-dialog release-item-dialog" aria-labelledby="release-item-title"
      @click.self="itemDialog?.close()">
      <section v-if="activeItem && detail" class="release-item-content">
        <header class="release-dialog-header">
          <h2 id="release-item-title">{{ activeItem.title }}</h2>
          <button type="button" class="mini-button release-dialog-close" aria-label="关闭备忘任务详情" @click="itemDialog?.close()">×</button>
        </header>
        <DeploymentCheckContent :item="activeItem" :plan-id="detail.id" :removed="itemState(activeItem) === 'removed'" />
      </section>
    </dialog>
  </dialog>

  <dialog ref="operationDialog" class="review-dialog summary-dialog release-dialog" aria-labelledby="release-operation-title" @close="actionPlan = null">
    <form v-if="actionPlan" class="stack-form" @submit.prevent="saveOperation">
      <header class="release-dialog-header"><h2 id="release-operation-title">{{ operation === 'history-refs' ? '修改历史发版记录' : operation === 'edit' ? '修改发版计划' : '确认发版' }}</h2><button type="button" class="mini-button release-dialog-close" aria-label="关闭" @click="operationDialog?.close()">×</button></header>
      <p>{{ actionPlan.project_name }} · {{ siteName(actionPlan.site) }} · {{ actionPlan.version.number }}</p>
      <template v-if="operation !== 'result'">
        <div v-if="operation === 'edit'" class="release-form-row">
          <label v-if="actionPlan.status === 'draft'">版本号<input v-model.trim="editNumber" type="text" pattern="(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)" maxlength="40" required /></label>
          <label>计划日期（北京时间）<input v-model="schedule" type="date" required /></label>
        </div>
        <div class="release-form-row">
          <GitLabRefPicker ref="editBranchPicker" v-model="editBranch" :project-id="actionPlan.project_id"
            :history-plan-id="operation === 'history-refs' ? actionPlan.id : undefined" kind="branches" :disabled="busy" />
          <GitLabRefPicker ref="editTagPicker" v-model="editTag" :project-id="actionPlan.project_id"
            :history-plan-id="operation === 'history-refs' ? actionPlan.id : undefined" kind="tags" :disabled="busy" />
        </div>
        <label v-if="operation === 'edit'">升级内容<textarea v-model="detailContent" rows="4" wrap="soft" /></label>
      </template>
      <template v-else>
        <fieldset class="release-fieldset release-outcomes">
          <legend>发版结果</legend>
          <label><input v-model="outcome" type="radio" name="release-outcome" value="succeeded" required />发版成功</label>
          <label><input v-model="outcome" type="radio" name="release-outcome" value="failed" required />发版失败</label>
        </fieldset>
        <label>{{ outcome === 'failed' ? '实际回滚日期（北京时间）' : '实际发版日期（北京时间）' }}<input v-model="actual" type="date" /></label>
        <small>留空时按北京时间当天保存。</small>
      </template>
      <p v-if="error" class="review-error" role="alert">{{ error }}</p>
      <div class="top-actions"><button class="primary-button" :disabled="busy || (operation === 'result' && !outcome)">保存</button></div>
    </form>
  </dialog>
</template>

<style scoped>
.deployment { min-width: 0; max-width: none; }
.release-toolbar { display: flex; flex-wrap: wrap; align-items: end; gap: .75rem; margin-block: .5rem 1rem; }
.release-toolbar label { display: grid; gap: .25rem; }
.release-toolbar input, .release-toolbar select { max-width: 14rem; }
:global(#deployment-page-actions) { display: contents; }
.memo-rows { min-height: 0; overflow-y: auto; flex: 1; }
.archive-tip { color: #bb152b; font-size: .9rem; }
.release-scope { display: flex; gap: .65rem; margin: 0; border: 2px solid currentColor; padding: .5rem; }
.release-scope legend { font-weight: 700; font-size: 12px; }
.release-scope label { display: flex; align-items: center; }
.release-scope input { width: auto; margin: 0; }
.release-pagination { justify-content: flex-start; flex-wrap: wrap; }
.release-table { max-width: 100%; overflow: auto; }
.release-table table { width: 100%; border-collapse: separate; border-spacing: 0; text-align: left; }
.release-table th, .release-table td { border-bottom: 1px solid var(--line, #cbd5e1); padding: .75rem; vertical-align: top; }
.release-matrix :is(td, th[scope="col"]) { min-width: 9rem; }
.release-matrix th:first-child { position: sticky; left: 0; z-index: 1; background: var(--panel, Canvas); min-width: 10rem; }
:global(.shell .work-area.deployment-overview-work-area) { display: flex; flex-direction: column; overflow: hidden; }
.deployment-overview { display: flex; flex-direction: column; min-height: 0; flex: 1; }
.deployment-overview .release-toolbar { flex-shrink: 0; }
.release-matrix thead th { position: sticky; top: 0; z-index: 2; background: var(--panel, Canvas); }
.release-matrix thead th:first-child { z-index: 3; }
.release-table small { display: block; }
.release-table a { overflow-wrap: anywhere; }
.release-muted, small { color: var(--muted, #596579); }
.release-link { cursor: pointer; text-align: left; background: none; padding: 0; border: 0; color: var(--primary, #135ab1); text-decoration: underline; }
.release-version { font-size: 1rem; font-weight: 700; }
.release-upcoming { display: block; margin-top: .5rem; padding: .25rem .4rem; text-align: left; border: 1px solid var(--line, #cbd5e1); border-radius: .35rem; cursor: pointer; }
.release-unconfigured { margin-top: 1rem; }
/* 行高固定，长文本和机房列表不改变各行占用空间。 */
.memo-rows table { table-layout: fixed; min-width: 80rem; font-size: 14px; }
.memo-rows :is(th, td) { padding: .5rem; vertical-align: middle; white-space: nowrap; }
.memo-rows th { position: sticky; top: 0; z-index: 1; background: var(--panel, Canvas); }
.memo-rows td { height: 4rem; line-height: 1.4; }
.memo-cut { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.memo-scroll { overflow: auto; max-height: 55dvh; }
.memo-scroll table { white-space: nowrap; font-size: 14px; }
.memo-scroll input { width: auto; }
.release-notes { white-space: pre-wrap; overflow-wrap: anywhere; }
.release-dropzone { display: grid; gap: .5rem; border: 1px dashed var(--line, #cbd5e1); border-radius: .4rem; padding: .75rem; }
.release-dropzone p { margin: 0; }
.release-dropzone input { max-width: 100%; }
.release-dropzone-active { outline: 2px solid currentColor; outline-offset: -2px; }
.release-attachments { display: grid; gap: .35rem; list-style: none; padding: 0; margin: .5rem 0; }
.release-attachments li { display: flex; align-items: center; gap: .5rem; overflow-wrap: anywhere; }
.release-attachments button { flex-shrink: 0; }
.release-targets { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr)); gap: .5rem; margin-block: .5rem; }
.release-targets label { display: flex; align-items: center; gap: .35rem; }
.release-targets label { flex-wrap: wrap; }
.release-targets label input, .release-outcomes input { width: auto; }
.release-site-version { border-radius: .25rem; padding: .12rem .35rem; background: #e7f2ff; color: #244f80; font-size: .72rem; overflow-wrap: anywhere; }
.release-site-version-empty { background: #eef0f3; color: #52606e; }
.release-form-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; gap: .75rem; }
.release-form-row label { min-width: 0; }
.release-dialog { width: min(46rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); overflow: auto; }
.release-dialog .release-toolbar { margin: 0; }
.release-fieldset { border: 1px solid var(--line, #cbd5e1); border-radius: .5rem; padding: .5rem .75rem; }
.release-choice-actions { display: flex; gap: .5rem; }
.release-upgrade-cell { display: flex; align-items: center; gap: 6px; }
.release-upgrade-summary { display: block; max-width: 12rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.release-row-actions { display: flex; flex-wrap: wrap; gap: .45rem; min-width: 12rem; }
.release-check-trigger { display: inline-flex; }
.release-check-trigger[title] button { pointer-events: none; }
.release-action-icon, .release-dialog-close { display: inline-grid; place-items: center; width: 34px; height: 34px; padding: 0; }
.release-action-icon svg { width: 16px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.release-confirm-button:enabled { background: #ccff00; }
.release-dialog-header, .release-check-summary { display: flex; justify-content: space-between; align-items: center; gap: .75rem; }
.release-dialog-header h2, .release-check-summary p { margin: 0; }
.release-dialog-close { flex: none; font-size: 1.35rem; line-height: 1; }
.release-check-summary { align-items: baseline; flex-wrap: wrap; }
.release-check-summary strong { color: #315838; }
.release-check-dialog { width: min(54rem, calc(100vw - 2rem)); }
.release-check-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .75rem; }
.release-check {
  position: relative; display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: .6rem;
  min-width: 0; height: auto; min-height: 6.5rem; padding: .75rem .75rem .75rem 2.65rem;
  border: 1px solid #cad6e0; border-radius: .65rem; background: #fff; cursor: pointer;
}
.release-check-done { border-color: #95c6a3; background: #f4fbf5; }
.release-check-removed { border-color: #d5d8de; background: #f0f1f3; color: #59606d; }
.release-check-removed .release-check-title { text-decoration: line-through; }
.release-check-state {
  position: absolute; top: .7rem; left: .7rem; display: grid; place-items: center;
  width: 1.5rem; height: 1.5rem; border-radius: 50%; background: #e8eef5; color: #354e69; font-weight: 900;
}
.release-check-done .release-check-state { background: #dbf2e1; color: #126129; }
.release-check-removed .release-check-state { background: #dfe2e7; color: #59606d; }
.release-check-copy {
  min-width: 0; display: flex; flex-direction: column; gap: .5rem;
  padding: 0; border: 0; background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer;
}
.release-check-meta { display: flex; gap: .6rem; align-items: center; flex-wrap: wrap; }
.release-check-meta small { white-space: nowrap; color: #52606e; font-size: 0.875rem; }
.release-check-author { font-weight: 500; color: #182334; }
.release-check-status { padding: 0 .4rem; border-radius: .25rem; background: #e8eef5; color: #354e69; }
.release-check-done .release-check-status { background: #dbf2e1; color: #126129; }
.release-check-removed .release-check-status { background: #dfe2e7; color: #59606d; }
.release-check-dispatch { color: #52606e; }
.release-check-title {
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3;
  overflow: hidden; word-break: break-word; line-height: 1.4; margin: 0;
}
.release-check-actions { display: grid; gap: .6rem; }
.release-check-actions button { pointer-events: auto; }
.release-item-dialog {
  position: fixed; inset: 0; margin: auto; width: min(32rem, calc(100vw - 2rem)); padding: 0;
  background: #fff; color: #182334; overflow-wrap: anywhere; transform-origin: top left;
}
.release-item-dialog::backdrop { background: rgb(14 28 43 / 35%); }
.release-item-content { padding: 1.25rem; }
.release-item-content h2 { min-width: 0; white-space: pre-wrap; }
.release-outcomes { display: flex; gap: .9rem; flex-wrap: wrap; }
.release-outcomes label { display: flex; align-items: center; gap: .35rem; }
@media (max-width: 660px) { .release-check-grid { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 480px) { .release-form-row { grid-template-columns: minmax(0, 1fr); } }
</style>
