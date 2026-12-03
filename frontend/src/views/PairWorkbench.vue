<template>
  <section class="page pair-page" data-testid="pair-workbench">
    <header class="page-head">
      <div>
        <h2>成对双模型对照</h2>
        <p class="page-desc">
          质检负责人多选案例发起整组对照，同案同正文分别调用两个模型版本；
          从已配对项回执核对已齐数据与待补算一侧，迟到回执与常规预测不计入报告。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create-pair" type="button" @click="openCreate">
          发起整组对照
        </button>
        <button class="btn" type="button" @click="showReports = !showReports">
          {{ showReports ? '返回任务列表' : '查看分歧报告' }}
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="pair-error">{{ errorMessage }}</p>
    <p v-if="infoMessage" class="info-text" data-testid="pair-info">{{ infoMessage }}</p>

    <!-- 报告列表 -->
    <div v-if="showReports" class="table-scroll">
      <table class="data-table" data-testid="report-table">
        <thead>
          <tr><th>报告编号</th><th>报告名称</th><th>案例数</th><th>分歧数</th><th>左侧版本</th><th>右侧版本</th><th>发布时间</th></tr>
        </thead>
        <tbody>
          <tr v-for="report in reports" :key="report.id">
            <td>{{ report.登记编号 }}</td>
            <td>{{ report.报告名称 }}</td>
            <td>{{ report.案例数量 }}</td>
            <td :class="{ 'abnormal-cell': report.分歧数量 > 0 }">{{ report.分歧数量 }}</td>
            <td>{{ report.left_model_version }}</td>
            <td>{{ report.right_model_version }}</td>
            <td>{{ report.发布时间 }}</td>
          </tr>
          <tr v-if="!reports.length"><td colspan="7" class="empty-state">暂无已发布的分歧报告</td></tr>
        </tbody>
      </table>
      <article v-for="report in reports" :key="`d-${report.id}`" class="report-detail" data-testid="report-detail">
        <h4>{{ report.报告名称 }}（{{ report.登记编号 }}）— 逐条关联两侧实际调用</h4>
        <div class="table-scroll"><table class="data-table">
          <thead>
            <tr>
              <th>案例</th><th>正文指纹</th>
              <th>左侧调用 / 回执</th><th>左侧预测</th>
              <th>右侧调用 / 回执</th><th>右侧预测</th><th>是否分歧</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in report.rows" :key="row.item_id" :data-divergence="String(row.is_divergence)">
              <td>{{ row.case_ref }}</td>
              <td class="fingerprint">{{ row.body_fingerprint }}</td>
              <td>#{{ row.left.call_id }} / 回执 {{ row.left.receipt_id ?? '—' }}</td>
              <td>{{ row.left.predicted_category ?? '—' }}</td>
              <td>#{{ row.right.call_id }} / 回执 {{ row.right.receipt_id ?? '—' }}</td>
              <td>{{ row.right.predicted_category ?? '—' }}</td>
              <td :class="{ 'abnormal-cell': row.is_divergence }">{{ row.is_divergence ? '分歧' : '一致' }}</td>
            </tr>
          </tbody>
        </table></div>
        <p v-if="report.rejected_receipts.length" class="reject-note">
          被拒候选（不计入报告，原因可查）：
          <span v-for="r in report.rejected_receipts" :key="r.receipt_id" class="reject-chip">
            {{ r.case_ref }} {{ r.side }} 调用#{{ r.call_id ?? '常规预测' }}：{{ r.reason }}
          </span>
        </p>
      </article>
    </div>

    <!-- 任务列表 -->
    <template v-else>
      <div class="table-scroll">
        <table class="data-table" data-testid="task-table">
          <thead>
            <tr><th>任务编号</th><th>任务名称</th><th>案例数</th><th>左侧版本</th><th>右侧版本</th><th>状态</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="task in tasks" :key="task.id" :data-testid="`task-row-${task.id}`">
              <td>{{ task.登记编号 }}</td>
              <td>{{ task.任务名称 }}</td>
              <td>{{ task.案例数量 }}</td>
              <td>{{ task.left_model_version }}</td>
              <td>{{ task.right_model_version }}</td>
              <td>{{ task.status }}</td>
              <td class="row-actions">
                <button class="link" type="button" @click="openTask(task.id)">打开核对</button>
              </td>
            </tr>
            <tr v-if="!tasks.length"><td colspan="7" class="empty-state">暂无成对任务，先发起一组整组对照</td></tr>
          </tbody>
        </table>
      </div>

      <!-- 任务核对详情 -->
      <article v-if="activeTask" class="task-detail" data-testid="task-detail">
        <header class="detail-head">
          <h3>{{ activeTask.task.任务名称 }}（{{ activeTask.task.登记编号 }}）</h3>
          <p>
            已齐 {{ activeTask.ready }} / {{ activeTask.total }}，待补 {{ activeTask.waiting }}
            <button class="btn" type="button" @click="reloadActive">刷新核对</button>
            <button class="btn" type="button" @click="onWriteResults">写入回执结果</button>
            <button
              class="btn primary" type="button" data-testid="publish-report"
              :disabled="activeTask.waiting > 0 || activeTask.task.status === '已发布'"
              @click="onPublish"
            >
              发布分歧报告
            </button>
          </p>
        </header>

        <div class="table-scroll"><table class="data-table" data-testid="check-table">
          <thead>
            <tr>
              <th>案例</th><th>配对状态</th><th>左侧采纳调用</th><th>右侧采纳调用</th>
              <th>缺失侧</th><th>已配对项回执</th><th>补算入口</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in activeTask.items" :key="row.item_id" :data-testid="`check-row-${row.item_id}`">
              <td>{{ row.case_ref }}</td>
              <td>{{ row.status === '已齐' ? '已齐' : '缺一侧' }}</td>
              <td>{{ row.left_adopted_call_id ? `#${row.left_adopted_call_id}` : '—' }}</td>
              <td>{{ row.right_adopted_call_id ? `#${row.right_adopted_call_id}` : '—' }}</td>
              <td :class="{ 'abnormal-cell': row.missing_sides.length }">
                {{ row.missing_sides.length ? row.missing_sides.map(sideLabel).join('、') : '无' }}
              </td>
              <td class="receipt-cell">
                <span
                  v-for="r in row.receipts" :key="r.receipt_id"
                  class="receipt-chip" :data-status="r.status"
                >
                  调用#{{ r.call_id ?? '常规' }}·{{ sideLabel(r.side) }}·{{ r.purpose }}·{{ r.status }}
                  <em v-if="r.reject_reason" :title="r.reject_reason">（{{ r.reject_reason }}）</em>
                </span>
              </td>
              <td class="row-actions">
                <button
                  v-for="side in row.missing_sides" :key="side"
                  class="link" type="button"
                  :data-testid="`recompute-${row.item_id}-${side}`"
                  @click="onRecompute(row.item_id, side)"
                >
                  补算{{ sideLabel(side) }}
                </button>
                <span v-if="!row.missing_sides">两侧已齐</span>
              </td>
            </tr>
          </tbody>
        </table></div>

        <h4>两侧实际调用（含作废与补算）</h4>
        <div class="table-scroll"><table class="data-table" data-testid="call-table">
          <thead><tr><th>调用</th><th>案例</th><th>侧别</th><th>模型</th><th>次数</th><th>状态</th><th>正文指纹</th><th>模拟送达</th></tr></thead>
          <tbody>
            <tr v-for="call in calls" :key="call.id" :data-testid="`call-row-${call.id}`">
              <td>#{{ call.id }}</td>
              <td>{{ itemRef(call.pair_item_id) }}</td>
              <td>{{ call.side_label }}</td>
              <td>#{{ call.model_id }}</td>
              <td>第 {{ call.attempt }} 次</td>
              <td :class="{ 'abnormal-cell': call.status === '已作废' }">{{ call.status }}</td>
              <td class="fingerprint">{{ call.body_fingerprint }}</td>
              <td class="row-actions">
                <button class="link" type="button" @click="openReceipt(call)">送对照回执</button>
              </td>
            </tr>
          </tbody>
        </table></div>
      </article>
    </template>

    <!-- 发起整组对照 -->
    <div v-if="showCreate" class="modal-backdrop" data-testid="create-pair-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>发起整组对照（同案同正文）</h3>
        <label class="create-field">
          <span>任务名称</span>
          <input v-model="createForm.task_name" data-testid="pair-name" required />
        </label>
        <fieldset class="create-field">
          <legend>选择案例（多选）</legend>
          <label v-for="c in cases" :key="c.id" class="check-line">
            <input type="checkbox" :value="c.id" v-model="createForm.case_ids" />
            {{ c.登记编号 }}：{{ c.案例描述 }}
          </label>
        </fieldset>
        <label class="create-field">
          <span>左侧模型版本</span>
          <select v-model.number="createForm.left_model_id" data-testid="pair-left-model" required>
            <option :value="0" disabled>请选择</option>
            <option v-for="m in confirmedModels" :key="m.id" :value="m.id">{{ m.版本号 }}（{{ m.登记编号 }}）</option>
          </select>
        </label>
        <label class="create-field">
          <span>右侧模型版本</span>
          <select v-model.number="createForm.right_model_id" data-testid="pair-right-model" required>
            <option :value="0" disabled>请选择</option>
            <option v-for="m in confirmedModels" :key="m.id" :value="m.id">{{ m.版本号 }}（{{ m.登记编号 }}）</option>
          </select>
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-pair">确认发起</button>
        </div>
      </form>
    </div>

    <!-- 模拟模型服务送达回执 -->
    <div v-if="receiptCall" class="modal-backdrop" data-testid="receipt-modal">
      <form class="modal" @submit.prevent="submitReceipt">
        <h3>送达对照回执（调用 #{{ receiptCall.id }} · {{ receiptCall.side_label }}）</h3>
        <p class="info-text">正文须与建任务快照一致；不一致或调用已作废的回执会被拒绝并留痕。</p>
        <label class="create-field">
          <span>预测类别</span>
          <input v-model="receiptForm.predicted_category" data-testid="receipt-category" required />
        </label>
        <label class="create-field">
          <span>置信度</span>
          <input v-model.number="receiptForm.confidence" type="number" step="0.01" min="0" max="1" required />
        </label>
        <label class="create-field">
          <span>案例正文（同案同正文校验）</span>
          <textarea v-model="receiptForm.case_body" rows="3" data-testid="receipt-body" required></textarea>
        </label>
        <label class="create-field">
          <span>判断依据</span>
          <input v-model="receiptForm.evidence" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="receiptCall = null">取消</button>
          <button class="btn primary" type="submit">送达</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  createPairTask,
  deliverPairReceipt,
  getPairCalls,
  getPairCheck,
  listPairReports,
  listPairTasks,
  publishPairReport,
  recomputePairSide,
  writePairResults,
} from '@/api/pair-service'
import type {
  CheckSnapshot,
  PairCall,
  PairReport,
  PairTask,
} from '@/api/pair-service'
import type { EntryRow } from '@/data/types'

const tasks = ref<PairTask[]>([])
const reports = ref<PairReport[]>([])
const cases = ref<EntryRow[]>([])
const confirmedModels = ref<EntryRow[]>([])
const activeTask = ref<CheckSnapshot | null>(null)
const calls = ref<PairCall[]>([])
const showReports = ref(false)
const showCreate = ref(false)
const errorMessage = ref('')
const infoMessage = ref('')

const createForm = ref({ task_name: '', case_ids: [] as number[], left_model_id: 0, right_model_id: 0 })
const receiptCall = ref<PairCall | null>(null)
const receiptForm = ref({ predicted_category: '', confidence: 0.8, case_body: '', evidence: '' })

function sideLabel(side: 'left' | 'right'): string {
  return side === 'left' ? '左侧' : '右侧'
}

function itemRef(itemId: number): string {
  const row = activeTask.value?.items.find((item) => item.item_id === itemId)
  return row ? row.case_ref : `#${itemId}`
}

function flashError(message: string) {
  errorMessage.value = message
  infoMessage.value = ''
}
function flashInfo(message: string) {
  infoMessage.value = message
  errorMessage.value = ''
}

async function reload() {
  try {
    const [taskList, casePage, modelPage, reportList] = await Promise.all([
      listPairTasks(),
      listEntries('case'),
      listEntries('model'),
      listPairReports(),
    ])
    tasks.value = taskList
    reports.value = reportList
    cases.value = casePage.items
    confirmedModels.value = modelPage.items.filter((row) => row.status === '已确认')
  } catch (error) {
    flashError(error instanceof Error ? error.message : '成对对照数据读取失败')
  }
}

function openCreate() {
  createForm.value = { task_name: '', case_ids: [], left_model_id: 0, right_model_id: 0 }
  showCreate.value = true
}

async function submitCreate() {
  errorMessage.value = ''
  if (!createForm.value.case_ids.length) {
    flashError('至少勾选一个案例才能发起整组对照')
    return
  }
  if (createForm.value.left_model_id === createForm.value.right_model_id) {
    flashError('两侧必须选择不同的模型版本')
    return
  }
  try {
    const result = await createPairTask(createForm.value)
    showCreate.value = false
    await reload()
    await openTask(result.entry.id)
    flashInfo('成对任务已创建，两侧调用按同一份案例正文生成')
  } catch (error) {
    flashError(error instanceof Error ? error.message : '发起对照失败')
  }
}

async function openTask(taskId: number) {
  try {
    activeTask.value = await getPairCheck(taskId)
    calls.value = await getPairCalls(taskId)
    showReports.value = false
  } catch (error) {
    flashError(error instanceof Error ? error.message : '核对视图读取失败')
  }
}

async function reloadActive() {
  if (!activeTask.value) return
  await openTask(activeTask.value.task.id)
}

async function onWriteResults() {
  if (!activeTask.value) return
  try {
    const result = await writePairResults(activeTask.value.task.id)
    flashInfo(result.message)
    await reloadActive()
    await reload()
  } catch (error) {
    flashError(error instanceof Error ? error.message : '写入结果失败')
  }
}

async function onPublish() {
  if (!activeTask.value) return
  try {
    const result = await publishPairReport(activeTask.value.task.id)
    flashInfo(`报告 ${result.entry.登记编号} 已发布，每条均关联两侧实际采纳调用`)
    await reloadActive()
    await reload()
  } catch (error) {
    flashError(error instanceof Error ? error.message : '发布失败')
  }
}

async function onRecompute(itemId: number, side: 'left' | 'right') {
  try {
    const result = await recomputePairSide(itemId, side)
    flashInfo(result.message)
    await reloadActive()
  } catch (error) {
    flashError(error instanceof Error ? error.message : '补算失败')
  }
}

function openReceipt(call: PairCall) {
  const item = cases.value.find((row) => String(row.id) === String(call.pair_item_id))
  receiptCall.value = call
  receiptForm.value = {
    predicted_category: '',
    confidence: 0.8,
    case_body: '',
    evidence: '',
  }
  void item
}

async function submitReceipt() {
  if (!receiptCall.value) return
  try {
    const result = await deliverPairReceipt(receiptCall.value.id, { ...receiptForm.value })
    if (!result.ok) {
      flashError(`回执被拒绝并已留痕：${result.message}`)
    } else {
      flashInfo(result.message)
    }
    receiptCall.value = null
    await reloadActive()
  } catch (error) {
    flashError(error instanceof Error ? error.message : '回执送达失败')
  }
}

onMounted(reload)
</script>

<style scoped>
.pair-page .detail-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.task-detail,
.report-detail {
  border: 1px solid var(--border-color, #d9dee7);
  border-radius: 10px;
  padding: 14px;
  margin-top: 16px;
  background: #fff;
}
.fingerprint {
  font-family: ui-monospace, monospace;
  font-size: 12px;
  color: #5b6472;
}
.abnormal-cell {
  color: #b42318;
  font-weight: 600;
}
.receipt-cell {
  max-width: 420px;
}
.receipt-chip {
  display: inline-block;
  margin: 2px;
  padding: 2px 8px;
  border-radius: 999px;
  background: #eef2ff;
  font-size: 12px;
}
.receipt-chip[data-status='已拒绝'] {
  background: #fef3f2;
  color: #b42318;
}
.receipt-chip[data-status='已采纳'] {
  background: #ecfdf3;
  color: #027a48;
}
.reject-chip {
  display: inline-block;
  margin: 2px;
  padding: 2px 8px;
  border-radius: 8px;
  background: #fef3f2;
  color: #b42318;
  font-size: 12px;
}
.reject-note {
  margin-top: 8px;
  color: #7a271a;
}
.check-line {
  display: block;
  margin: 4px 0;
}
.info-text {
  color: #075985;
}
</style>
