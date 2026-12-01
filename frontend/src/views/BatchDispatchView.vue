<template>
  <section class="page batch-dispatch" data-testid="batch-dispatch-page">
    <header class="page-head">
      <div>
        <h2>检查批次派单</h2>
        <p class="page-desc">
          从一轮安全检查的隐患中多选条目批量派发整改，生成整改派单批次；班组按条接单、逐条记录复核，
          同箱同挂牌组两项均通过后才可摘牌恢复用电。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="dispatch-refresh" type="button" :disabled="loading" @click="reloadAll">
          {{ loading ? '加载中…' : '刷新' }}
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">安全检查轮次</span><strong class="stat-value">{{ rounds.length }}</strong></article>
      <article class="stat-card"><span class="stat-label">隐患条目</span><strong class="stat-value">{{ hazardCount }}</strong></article>
      <article class="stat-card"><span class="stat-label">派单批次</span><strong class="stat-value">{{ batches.length }}</strong></article>
      <article class="stat-card">
        <span class="stat-label">当前批次复核通过</span>
        <strong class="stat-value">{{ current?.gate.passed_count ?? 0 }}/{{ current?.gate.total ?? 0 }}</strong>
      </article>
    </div>

    <p v-if="notice" class="notice" :class="notice.type" role="status" data-testid="dispatch-notice">{{ notice.text }}</p>

    <!-- ① 多选隐患、批量派发 / 重送原批 -->
    <section class="panel" data-testid="dispatch-create-panel">
      <h3>① 选择一轮检查的隐患，批量派发</h3>
      <div v-if="!rounds.length" class="empty-state">暂无安全检查轮次与隐患数据。</div>
      <div class="round-grid">
        <article
          v-for="round in rounds"
          :key="round.round_ref"
          class="round-card"
          :class="{ active: activeRoundRef === round.round_ref }"
          :data-testid="`round-${round.round_ref}`"
          @click="selectRound(round.round_ref)"
        >
          <div class="round-head">
            <strong>{{ round.safety.登记编号 }}</strong>
            <span class="badge" :class="round.gate.all_passed ? 'ok' : 'warn'">
              {{ round.gate.passed_count }}/{{ round.gate.total }} 已复核通过
            </span>
          </div>
          <div class="round-meta">{{ round.safety.检查日期 }} · {{ round.safety.检查部位 }} · 负责人 {{ round.safety.负责人 }}</div>
          <label
            v-for="item in round.hazards"
            :key="item.hazard.隐患编号"
            class="hazard-check"
            :class="{ disabled: activeRoundRef !== round.round_ref }"
          >
            <input
              type="checkbox"
              :checked="isSelected(item.hazard.隐患编号)"
              :data-testid="`hazard-check-${item.hazard.隐患编号}`"
              @change="toggleHazard(item.hazard.隐患编号)"
            />
            <span class="hazard-code">{{ item.hazard.隐患编号 }}</span>
            <span class="hazard-body">
              <span class="hazard-desc">{{ item.hazard.隐患描述 }}</span>
              <span class="hazard-sub">{{ item.hazard.检查部位 }} ｜ 挂牌 {{ item.hazard.挂牌组 }}</span>
            </span>
            <span class="badge" :class="statusClass(item.order.status || '待派单')">{{ item.order.status || '待派单' }}</span>
          </label>
        </article>
      </div>

      <form class="dispatch-form" @submit.prevent="submitDispatch">
        <label class="form-field">
          <span>派单人（安全员）</span>
          <input v-model="form.dispatcher" data-testid="dispatch-dispatcher" placeholder="王安全员" />
        </label>
        <label class="form-field">
          <span>批次编号（留空自动生成；重送原批填原编号）</span>
          <input v-model="form.batchNo" data-testid="dispatch-batch-no" placeholder="如 PC-20261201-LDX01-01" />
        </label>
        <label class="form-field">
          <span>整改期限</span>
          <input v-model="form.dueDate" data-testid="dispatch-due" placeholder="2026-12-02" />
        </label>
        <label class="form-field wide">
          <span>派发备注</span>
          <input v-model="form.remark" data-testid="dispatch-remark" placeholder="同一挂牌保护、分批复核等说明" />
        </label>
        <div class="form-actions">
          <button class="btn primary" type="submit" data-testid="dispatch-submit" :disabled="busy || selectedCodes.length === 0">
            {{ busy ? '提交中…' : `批量派发选中 ${selectedCodes.length} 项（同号重送=补发保留）` }}
          </button>
        </div>
      </form>

      <div v-if="lastResults.length" class="result-box" data-testid="dispatch-results">
        <div v-for="r in lastResults" :key="`${r.hazard_code}-${r.order_id}`" class="result-line" :class="r.ok ? 'ok' : 'bad'">
          <span class="badge" :class="outcomeClass(r.outcome)">{{ outcomeLabel(r.outcome) }}</span>
          <strong>{{ r.hazard_code }}</strong>
          <span v-if="r.order_no">整改单 {{ r.order_no }}<template v-if="r.team"> ｜ 班组 {{ r.team }}</template></span>
          <span class="result-msg">{{ r.message }}</span>
        </div>
      </div>
    </section>

    <!-- ② 批次逐条办理 + 挂牌闸门 -->
    <section class="panel" data-testid="batch-work-panel">
      <h3>② 整改派单批次逐条接单、记录复核</h3>
      <div class="batch-picker">
        <button
          v-for="b in batches"
          :key="b.batch.批次编号"
          type="button"
          class="batch-chip"
          :class="{ active: currentBatchNo === b.batch.批次编号 }"
          :data-testid="`batch-chip-${b.batch.批次编号}`"
          @click="selectBatch(b.batch.批次编号)"
        >
          {{ b.batch.批次编号 }}
          <span class="badge" :class="statusClass(b.batch.批次状态)">{{ b.batch.批次状态 }}</span>
        </button>
        <span v-if="!batches.length" class="empty-state">尚未生成派单批次，请先在上方派发。</span>
      </div>

      <template v-if="current">
        <div class="batch-head">
          <div>
            <h4>{{ current.batch.批次编号 }}</h4>
            <p class="muted">
              来源检查 {{ current.batch.来源检查 }} ｜ {{ current.batch.检查日期 }} ｜ 派单人 {{ current.batch.派单人 }}
              ｜ 创建 {{ current.batch.创建时间 }}
            </p>
          </div>
          <div class="batch-counters">
            <span>派发 {{ current.batch.派发项数 }}</span>
            <span>已接单 {{ current.batch.已接单数 }}</span>
            <span>复核通过 {{ current.batch.复核通过数 }}</span>
          </div>
        </div>

        <div class="gate-panel" :class="current.gate.all_passed ? 'open' : 'locked'" data-testid="tag-gate">
          <div class="gate-title">
            <span class="gate-icon">{{ current.gate.all_passed ? '✅' : '🔒' }}</span>
            <div>
              <strong>{{ current.gate.protected_object }} ｜ 挂牌组 {{ current.gate.tag_group }}</strong>
              <p class="muted">
                摘牌范围：{{ current.gate.all_passed ? current.gate.releasable_codes.join('、') + '（整箱可恢复用电）' : '暂不可摘牌（两项全部通过本轮复核前不得许可）' }}
              </p>
            </div>
          </div>
          <ul v-if="current.gate.blockers.length" class="blocker-list" data-testid="gate-blockers">
            <li v-for="b in current.gate.blockers" :key="b">{{ b }}</li>
          </ul>
          <p v-if="current.gate.out_of_scope_records.length" class="muted scope-note">
            范围外记录（不能替本箱放行）：
            <span v-for="rec in current.gate.out_of_scope_records" :key="rec.report_no">
              {{ rec.report_no }}（{{ rec.result }}）；
            </span>
          </p>
          <div class="gate-actions">
            <input v-model="operator" class="inline-input" data-testid="tag-operator" placeholder="办理人（安全员）" />
            <button class="btn" type="button" data-testid="tag-request" :disabled="busy" @click="onTagRequest">
              从原批次提出摘牌
            </button>
            <button class="btn primary" type="button" data-testid="tag-release" :disabled="busy" @click="onTagRelease">
              安全员核对后摘牌、恢复用电
            </button>
          </div>
          <p v-if="tagFeedback" class="gate-feedback" :class="tagFeedback.ok ? 'ok' : 'bad'" data-testid="tag-feedback">{{ tagFeedback.message }}</p>
        </div>

        <div class="table-scroll"><table class="data-table item-table">
          <thead>
            <tr>
              <th>隐患</th><th>问题/部位</th><th>整改单原编号</th><th>责任班组</th><th>状态/复核结论</th><th>逐条办理</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in current.items" :key="item.order_id ?? item.hazard_code" :data-testid="`order-row-${item.order_id}`">
              <td><strong>{{ item.hazard_code }}</strong><br /><span class="muted">{{ item.box }} / {{ item.tag_group }}</span></td>
              <td class="wrap-cell">{{ item.hazard_desc }}<br /><span class="muted">{{ item.location }}</span></td>
              <td>{{ item.order_no || '—' }}<br /><span class="muted" v-if="item.passed_at">通过时点 {{ item.passed_at }}</span></td>
              <td>
                {{ item.team || '未领取' }}
                <span v-if="item.designated_team && item.designated_team !== item.team" class="badge warn">指定 {{ item.designated_team }}</span>
              </td>
              <td>
                <span class="badge" :class="statusClass(item.status)">{{ item.status }}</span>
                <div v-if="item.review_result" class="review-line">复核：{{ item.review_result }}<span v-if="item.reviewer">（{{ item.reviewer }}）</span></div>
                <details v-if="item.flow.length || item.reassignments.length" class="flow-details">
                  <summary>流转记录 {{ item.flow.length + item.reassignments.length }}</summary>
                  <ul class="flow-list">
                    <li v-for="(ev, idx) in item.flow" :key="`f${idx}`">{{ ev.at }} {{ ev.action }}：{{ ev.detail }}</li>
                    <li v-for="(ev, idx) in item.reassignments" :key="`r${idx}`">
                      {{ ev.at }} 改派：{{ ev.from_team }} → {{ ev.to_team }}（{{ ev.operator }}）
                    </li>
                  </ul>
                </details>
              </td>
              <td class="action-cell">
                <template v-if="item.order_id">
                  <div v-if="item.status === '待接单'" class="action-stack">
                    <input v-model="teamDrafts[item.order_id]" class="inline-input" :data-testid="`team-input-${item.order_id}`"
                           :placeholder="item.designated_team ? `指定班组 ${item.designated_team}` : '接单班组'" />
                    <button class="btn primary small" type="button" :data-testid="`accept-${item.order_id}`" :disabled="busy"
                            @click="runItemAction(item, 'accept', { team: teamDrafts[item.order_id] || item.designated_team })">
                      班组接单
                    </button>
                    <div class="reassign-row">
                      <input v-model="reassignDrafts[item.order_id]" class="inline-input" :data-testid="`reassign-input-${item.order_id}`" placeholder="改派给…" />
                      <button class="btn small" type="button" :data-testid="`reassign-${item.order_id}`" :disabled="busy"
                              @click="runItemAction(item, 'reassign', { team: reassignDrafts[item.order_id], operator: operator })">
                        改派
                      </button>
                    </div>
                  </div>
                  <div v-else-if="item.status === '整改中' || item.status === '复核不通过'" class="action-stack">
                    <input v-model="noteDrafts[item.order_id]" class="inline-input" :data-testid="`note-input-${item.order_id}`" placeholder="整改说明" />
                    <button class="btn primary small" type="button" :data-testid="`complete-${item.order_id}`" :disabled="busy"
                            @click="runItemAction(item, 'complete', { note: noteDrafts[item.order_id], operator: teamDrafts[item.order_id] || item.team })">
                      完成整改送复核
                    </button>
                  </div>
                  <div v-else-if="item.status === '待复核'" class="action-stack">
                    <input v-model="noteDrafts[item.order_id]" class="inline-input" :data-testid="`review-note-${item.order_id}`" placeholder="复核意见" />
                    <div class="btn-row">
                      <button class="btn primary small" type="button" :data-testid="`review-pass-${item.order_id}`" :disabled="busy"
                              @click="runItemAction(item, 'review', { result: '通过', reviewer: operator || '王安全员', note: noteDrafts[item.order_id] })">
                        复核通过
                      </button>
                      <button class="btn danger small" type="button" :data-testid="`review-fail-${item.order_id}`" :disabled="busy"
                              @click="runItemAction(item, 'review', { result: '不通过', reviewer: operator || '王安全员', note: noteDrafts[item.order_id] })">
                        复核不通过
                      </button>
                    </div>
                  </div>
                  <div v-else-if="item.status === '复核通过'" class="action-stack">
                    <button class="btn small" type="button" :data-testid="`settle-${item.order_id}`" :disabled="busy"
                            @click="runItemAction(item, 'settle', { operator: item.team })">
                      该条结清（不影响同箱摘牌）
                    </button>
                  </div>
                  <span v-else class="muted">{{ item.status }}</span>
                </template>
              </td>
            </tr>
          </tbody>
        </table></div>

        <div v-if="current.safety_sync" class="sync-panel" data-testid="safety-sync">
          <h4>已同步到安全检查 {{ current.batch.来源检查 }} 的逐项结论与可摘牌范围</h4>
          <table class="data-table">
            <thead><tr><th>隐患</th><th>整改单</th><th>班组</th><th>状态</th><th>复核结论</th><th>通过时点</th><th>可结清</th></tr></thead>
            <tbody>
              <tr v-for="row in current.safety_sync.逐项结论" :key="row.隐患编号">
                <td>{{ row.隐患编号 }}</td><td>{{ row.整改单编号 }}</td><td>{{ row.责任班组 || '—' }}</td>
                <td>{{ row.当前状态 }}</td><td>{{ row.复核结论 || '—' }}</td>
                <td>{{ row.复核通过时间 || '—' }}</td><td>{{ row.可结清 ? '是' : '否' }}</td>
              </tr>
            </tbody>
          </table>
          <p class="muted">
            当前可摘牌范围：
            <strong :class="current.safety_sync.可恢复用电 ? 'ok-text' : 'bad-text'">
              {{ current.safety_sync.可摘牌范围.length ? current.safety_sync.可摘牌范围.join('、') : '无（两项均通过前不许可恢复用电）' }}
            </strong>
          </p>
        </div>
      </template>
      <p v-else class="empty-state">选择上方批次查看逐条办理与摘牌闸门。</p>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  dispatchBatch,
  fetchBatches,
  fetchRounds,
  orderAction,
  tagRelease,
  tagRequest,
  type BatchResultItem,
  type BatchView,
  type RoundView,
} from '@/api/dispatch'

const rounds = ref<RoundView[]>([])
const batches = ref<BatchView[]>([])
const activeRoundRef = ref('')
const selected = reactive<Record<string, boolean>>({})
const currentBatchNo = ref('')
const current = ref<BatchView | null>(null)
const loading = ref(false)
const busy = ref(false)
const notice = ref<{ type: 'ok' | 'error'; text: string } | null>(null)
const lastResults = ref<BatchResultItem[]>([])
const tagFeedback = ref<{ ok: boolean; message: string } | null>(null)
const operator = ref('王安全员')
const teamDrafts = reactive<Record<number, string>>({})
const noteDrafts = reactive<Record<number, string>>({})
const reassignDrafts = reactive<Record<number, string>>({})
const form = reactive({ dispatcher: '王安全员', batchNo: 'PC-20261201-LDX01-01', dueDate: '2026-12-02', remark: '' })

const hazardCount = computed(() => rounds.value.reduce((sum, r) => sum + r.hazards.length, 0))
const selectedCodes = computed(() => Object.keys(selected).filter((code) => selected[code]))

function isSelected(code: string): boolean {
  return Boolean(selected[code])
}

function selectRound(refCode: string) {
  if (activeRoundRef.value === refCode) return
  activeRoundRef.value = refCode
  for (const key of Object.keys(selected)) delete selected[key]
  const round = rounds.value.find((r) => r.round_ref === refCode)
  if (round && form.batchNo === '') form.batchNo = `PC-${new Date().toISOString().slice(0, 10).replace(/-/g, '')}-${round.round_ref.slice(-4)}`
}

function toggleHazard(code: string) {
  if (!activeRoundRef.value) {
    notice.value = { type: 'error', text: '请先选择一个安全检查轮次' }
    return
  }
  selected[code] = !selected[code]
}

function showNotice(type: 'ok' | 'error', text: string) {
  notice.value = { type, text }
}

async function reloadRounds() {
  const payload = await fetchRounds()
  rounds.value = payload.rounds
  if (!activeRoundRef.value && rounds.value.length) {
    activeRoundRef.value = rounds.value[0].round_ref
  }
}

async function reloadBatches(keep?: string) {
  const payload = await fetchBatches()
  batches.value = payload.items
  const target = keep ?? currentBatchNo.value
  if (target) {
    const found = batches.value.find((b) => b.batch.批次编号 === target)
    current.value = found ?? null
  }
}

async function reloadAll() {
  loading.value = true
  try {
    await reloadRounds()
    await reloadBatches()
    if (currentBatchNo.value) await selectBatch(currentBatchNo.value)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '数据加载失败')
  } finally {
    loading.value = false
  }
}

async function selectBatch(no: string) {
  currentBatchNo.value = no
  const found = batches.value.find((b) => b.batch.批次编号 === no)
  current.value = found ?? null
  tagFeedback.value = null
}

async function submitDispatch() {
  busy.value = true
  notice.value = null
  try {
    const payload = {
      batch_no: form.batchNo.trim() || undefined,
      safety_ref: activeRoundRef.value || undefined,
      hazard_codes: selectedCodes.value,
      dispatcher: form.dispatcher.trim() || undefined,
      due_date: form.dueDate.trim() || undefined,
      remark: form.remark.trim() || undefined,
    }
    const result = await dispatchBatch(payload)
    lastResults.value = result.results ?? []
    if (!result.ok) {
      showNotice('error', result.message || '派发失败')
      return
    }
    showNotice('ok', result.message)
    for (const code of selectedCodes.value) selected[code] = false
    await reloadRounds()
    await reloadBatches(result.batch_no)
    if (result.batch_no) await selectBatch(result.batch_no)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '派发请求失败')
  } finally {
    busy.value = false
  }
}

async function runItemAction(item: BatchView['items'][number], action: 'accept' | 'complete' | 'review' | 'settle' | 'reassign', body: Record<string, unknown>) {
  if (!item.order_id) return
  busy.value = true
  notice.value = null
  try {
    const result = await orderAction(item.order_id, action, body)
    if (!result.ok) {
      showNotice('error', result.message || '操作被拒绝')
    } else {
      showNotice('ok', result.message)
    }
    teamDrafts[item.order_id] = ''
    noteDrafts[item.order_id] = ''
    reassignDrafts[item.order_id] = ''
    await reloadRounds()
    await reloadBatches()
    if (currentBatchNo.value) await selectBatch(currentBatchNo.value)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '操作请求失败')
  } finally {
    busy.value = false
  }
}

async function onTagRequest() {
  if (!current.value) return
  busy.value = true
  try {
    const result = await tagRequest(current.value.batch.批次编号, { operator: operator.value })
    tagFeedback.value = { ok: result.ok, message: result.message }
    if (!result.ok) showNotice('error', result.message)
    else showNotice('ok', result.message)
    await reloadRounds()
    await reloadBatches()
    await selectBatch(current.value.batch.批次编号)
    if (tagFeedback.value && result.gate) tagFeedback.value = { ok: result.ok, message: result.message }
  } catch (error) {
    tagFeedback.value = { ok: false, message: error instanceof Error ? error.message : '摘牌申请失败' }
  } finally {
    busy.value = false
  }
}

async function onTagRelease() {
  if (!current.value) return
  busy.value = true
  try {
    const result = await tagRelease(current.value.batch.批次编号, { operator: operator.value })
    tagFeedback.value = { ok: result.ok, message: result.message }
    showNotice(result.ok ? 'ok' : 'error', result.message)
    await reloadRounds()
    await reloadBatches()
    await selectBatch(current.value.batch.批次编号)
  } catch (error) {
    tagFeedback.value = { ok: false, message: error instanceof Error ? error.message : '摘牌许可失败' }
  } finally {
    busy.value = false
  }
}

function statusClass(status: string): string {
  if (['复核通过', '已结清', '已闭环', '已摘牌', 'ok'].includes(status)) return 'ok'
  if (['待复核', '整改中', '部分接单', '申请摘牌'].includes(status)) return 'info'
  if (['复核不通过', '已撤回', '挂牌中'].includes(status)) return status === '挂牌中' ? 'warn' : 'bad'
  return 'muted'
}

function outcomeClass(outcome: string): string {
  return { issued: 'info', reissued: 'warn', kept: 'ok', conflict: 'bad' }[outcome] ?? 'muted'
}

function outcomeLabel(outcome: string): string {
  return { issued: '新派发', reissued: '补发', kept: '保留原单', conflict: '冲突' }[outcome] ?? outcome
}

onMounted(reloadAll)
</script>

<style scoped>
.batch-dispatch .panel { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
.batch-dispatch h3 { margin: 0 0 12px; font-size: 16px; }
.batch-dispatch h4 { margin: 0 0 8px; font-size: 14px; }
.muted { color: var(--muted); font-size: 12px; }
.notice { border-radius: 8px; padding: 10px 12px; font-size: 13px; margin-bottom: 12px; }
.notice.ok { background: #ecfdf3; border: 1px solid #abefc6; color: #067647; }
.notice.error { background: #fef3f2; border: 1px solid #fecdca; color: #b42318; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #eef2f7; color: #475467; white-space: nowrap; }
.badge.ok { background: #ecfdf3; color: #067647; }
.badge.warn { background: #fffaeb; color: #b54708; }
.badge.info { background: #eff8ff; color: #175cd3; }
.badge.bad { background: #fef3f2; color: #b42318; }
.badge.muted { background: #f2f4f7; color: #667085; }
.round-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 12px; margin-bottom: 14px; }
.round-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px; cursor: pointer; background: #fbfcfd; }
.round-card.active { border-color: var(--brand); box-shadow: 0 0 0 2px rgb(31 111 235 / 12%); background: #fff; }
.round-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
.round-meta { font-size: 12px; color: var(--muted); margin-bottom: 8px; }
.hazard-check { display: flex; align-items: flex-start; gap: 8px; padding: 8px; border-top: 1px dashed var(--border); cursor: pointer; }
.hazard-check.disabled { opacity: 0.55; }
.hazard-code { font-weight: 700; color: var(--brand); min-width: 34px; }
.hazard-body { flex: 1; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.hazard-desc { font-size: 13px; }
.hazard-sub { font-size: 12px; color: var(--muted); }
.dispatch-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; }
.form-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); min-width: 180px; flex: 1; }
.form-field.wide { flex: 2; min-width: 260px; }
.form-field input, .inline-input { border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 13px; width: 100%; }
.form-actions { display: flex; align-items: flex-end; }
.result-box { margin-top: 12px; border-top: 1px solid var(--border); padding-top: 10px; display: flex; flex-direction: column; gap: 6px; }
.result-line { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 13px; }
.result-line.ok { color: #067647; }
.result-line.bad { color: #b42318; }
.result-msg { color: var(--muted); font-size: 12px; }
.batch-picker { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.batch-chip { display: inline-flex; align-items: center; gap: 8px; border: 1px solid var(--border); background: #fff; border-radius: 999px; padding: 6px 12px; font-size: 13px; cursor: pointer; }
.batch-chip.active { border-color: var(--brand); background: #eff8ff; font-weight: 700; }
.batch-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.batch-counters { display: flex; gap: 12px; font-size: 13px; color: var(--muted); }
.gate-panel { border-radius: 10px; padding: 14px; margin-bottom: 14px; border: 1px solid; }
.gate-panel.locked { background: #fffaeb; border-color: #fedf89; }
.gate-panel.open { background: #ecfdf3; border-color: #abefc6; }
.gate-title { display: flex; gap: 10px; align-items: flex-start; }
.gate-icon { font-size: 22px; }
.blocker-list { margin: 10px 0 0; padding-left: 20px; color: #b54708; font-size: 13px; display: flex; flex-direction: column; gap: 4px; }
.scope-note { margin: 10px 0 0; }
.gate-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 12px; }
.gate-actions .inline-input { width: 160px; }
.gate-feedback { margin: 10px 0 0; font-size: 13px; }
.gate-feedback.ok { color: #067647; }
.gate-feedback.bad { color: #b42318; }
.item-table .wrap-cell { max-width: 260px; }
.action-cell { min-width: 210px; }
.action-stack { display: flex; flex-direction: column; gap: 6px; align-items: stretch; }
.btn.small { padding: 4px 10px; font-size: 12px; }
.btn.danger { border-color: #fecdca; color: #b42318; background: #fff; }
.btn-row { display: flex; gap: 6px; }
.reassign-row { display: flex; gap: 6px; }
.reassign-row .inline-input { min-width: 0; }
.review-line { font-size: 12px; margin-top: 4px; }
.flow-details { margin-top: 6px; font-size: 12px; }
.flow-list { margin: 6px 0 0; padding-left: 16px; color: var(--muted); display: flex; flex-direction: column; gap: 2px; }
.sync-panel { margin-top: 16px; }
.ok-text { color: #067647; }
.bad-text { color: #b42318; }
</style>
