<template>
  <section class="page" data-module="site_signoff">
    <header class="page-head">
      <div>
        <h2>现场签收</h2>
        <p class="page-desc">
          验收清单逐条线上签收：导入现场签收清单，用展位验收项与消防/配电巡检凭据形成逐项回执，
          整份回传就绪后交场核销，并凭消防结果独立办理通道交接。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-import" type="button" @click="showImport = true">
          导入签收清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">签收单数</span>
        <strong class="stat-value">{{ headers.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待回传完成</span>
        <strong class="stat-value">{{ pendingReturn }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">已回传</span>
        <strong class="stat-value">{{ returnedCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">通道交接单</span>
        <strong class="stat-value">{{ detail?.channel_handovers.length ?? 0 }}</strong>
      </article>
    </div>

    <table class="data-table" data-testid="signoff-header-table">
      <thead>
        <tr>
          <th>接收号</th>
          <th>回执编号</th>
          <th>材料编号</th>
          <th>文件指纹</th>
          <th>重传次数</th>
          <th>范围</th>
          <th>当前状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="header in headers"
          :key="header.id"
          :data-testid="`header-row-${header.id}`"
          :data-status="header.status"
          :class="{ selected: detail && detail.header.id === header.id }"
        >
          <td>{{ header.接收号 || '—（未接收）' }}</td>
          <td>{{ header.回执编号 || '—' }}</td>
          <td>{{ header.材料编号 || '—' }}</td>
          <td>{{ header.文件指纹 || '—' }}</td>
          <td>{{ header.重传次数 }}</td>
          <td>{{ header.范围 }}</td>
          <td>{{ header.status }}</td>
          <td class="row-actions">
            <button class="link" type="button" data-testid="open-detail" @click="openDetail(header.id)">
              打开
            </button>
          </td>
        </tr>
        <tr v-if="!headers.length">
          <td colspan="8" class="empty-state">暂无现场签收单，可先导入签收清单 CSV</td>
        </tr>
      </tbody>
    </table>

    <template v-if="detail">
      <header class="page-head detail-head">
        <div>
          <h3>签收单 {{ detail.header.id }} 逐项回执</h3>
          <p class="page-desc">
            接收号 {{ detail.header.接收号 || '—' }} ｜ 回执编号 {{ detail.header.回执编号 || '—' }}
            ｜ 材料编号 {{ detail.header.材料编号 || '—' }} ｜ 回传状态：{{ detail.header.status }}
          </p>
        </div>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="receive-file" @click="openFileModal('receive')">
            接收文件
          </button>
          <button class="btn" type="button" data-testid="retransmit-file" @click="openFileModal('retransmit')">
            重传原文件
          </button>
          <button class="btn" type="button" data-testid="channel-handover" @click="onChannelHandover">
            办理通道交接
          </button>
          <button class="btn" type="button" data-testid="return-complete" @click="onCompleteReturn">
            完成整份回传
          </button>
          <a class="btn" :href="exportUrl(detail.header.id)" data-testid="export-detail">导出回执CSV</a>
        </div>
      </header>

      <table class="data-table" data-testid="signoff-item-table">
        <thead>
          <tr>
            <th>展位编号</th>
            <th>点位</th>
            <th>验收项</th>
            <th>凭据类型</th>
            <th>采纳凭据</th>
            <th>回执编号</th>
            <th>材料编号</th>
            <th>状态</th>
            <th>待复验</th>
            <th>已核销</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in detail.items" :key="item.id" :data-testid="`item-row-${item.id}`" :data-status="item.status">
            <td>{{ item.展位编号 }}</td>
            <td>{{ item.点位 }}</td>
            <td>{{ item.验收项 }}</td>
            <td>{{ item.凭据类型 }}</td>
            <td>{{ item.凭据编号 || '—' }}</td>
            <td>{{ item.回执编号 || '—' }}</td>
            <td>{{ item.材料编号 || '—' }}</td>
            <td>{{ item.status }}</td>
            <td>{{ item.待复验 ? '是' : '否' }}</td>
            <td>{{ item.已核销 ? '是' : '否' }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`sign-${item.id}`" @click="onSignoffItem(item.id)">
                逐条签收
              </button>
              <button
                v-if="item.待复验"
                class="link"
                type="button"
                :data-testid="`reinspect-${item.id}`"
                @click="onReinspect(item.id)"
              >
                补验
              </button>
            </td>
          </tr>
        </tbody>
      </table>

      <section class="writeoff-panel">
        <h3>交场核销</h3>
        <p class="page-desc">
          只能核销本清单所列展位和点位；整份回传就绪、消防与供电凭据均已采纳后才能核销，
          核销会关联当时的凭据编号。
        </p>
        <form class="filter-bar" @submit.prevent="onWriteoff">
          <label class="filter-item">
            <span>交场单ID</span>
            <input v-model="handoverId" data-testid="writeoff-handover-id" required />
          </label>
          <label class="filter-item">
            <span>接收号</span>
            <input v-model="acceptanceNo" data-testid="writeoff-acceptance-no" required />
          </label>
          <button class="btn" type="button" data-testid="writeoff-precheck" @click="onPrecheck">前置校验</button>
          <button class="btn primary" type="submit" data-testid="writeoff-submit">交场核销</button>
        </form>
      </section>

      <section v-if="detail.channel_handovers.length" class="channel-panel">
        <h3>通道交接记录（凭消防结果独立办理）</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>通道交接编号</th><th>展位</th><th>点位</th><th>消防凭据</th><th>回执编号</th><th>材料编号</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in detail.channel_handovers" :key="row.id">
              <td>{{ row.通道交接编号 }}</td>
              <td>{{ row.展位编号 }}</td>
              <td>{{ row.点位 }}</td>
              <td>{{ row.消防凭据编号 }}</td>
              <td>{{ row.回执编号 }}</td>
              <td>{{ row.材料编号 }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>

    <div v-if="showImport" class="modal-backdrop" data-testid="import-modal">
      <form class="modal" @submit.prevent="onImport">
        <h3>导入现场签收清单 CSV</h3>
        <p class="page-desc">必填列：展位编号、点位、验收项、凭据类型（消防/配电）。导入后为草稿，接收文件才生成回执。</p>
        <label class="create-field">
          <span>CSV 原文</span>
          <textarea v-model="csvText" data-testid="import-csv" rows="8" class="csv-input" required></textarea>
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showImport = false">取消</button>
          <button class="btn primary" type="submit" data-testid="import-submit">确认导入</button>
        </div>
      </form>
    </div>

    <div v-if="fileModal.mode" class="modal-backdrop" data-testid="file-modal">
      <form class="modal" @submit.prevent="onFileSubmit">
        <h3>{{ fileModal.mode === 'receive' ? '接收文件' : '重传原文件' }}</h3>
        <p class="page-desc">
          同一次现场签收重传只有一个回执编号、材料编号保持不变；重传必须提交与原文件一致的指纹。
        </p>
        <label class="create-field">
          <span>文件指纹</span>
          <input v-model="fileModal.fingerprint" data-testid="file-fingerprint" required />
        </label>
        <label class="create-field">
          <span>文件名</span>
          <input v-model="fileModal.filename" data-testid="file-filename" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="fileModal.mode = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="file-submit">确认</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ headers.length }} 张现场签收单</span>
      <span v-if="message" :class="messageOk ? 'ok-text' : 'error-text'">{{ message }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  channelHandover,
  completeReturn,
  exportUrl,
  fetchSignoffDetail,
  importChecklist,
  listSignoffs,
  receiveFile,
  reinspectItem,
  retransmitFile,
  signoffItemLine,
  writeoffHandover,
  writeoffPrecheck,
} from '@/api/site-signoff-client'
import type { SignoffDetail, SignoffHeader } from '@/api/site-signoff-client'

const headers = ref<SignoffHeader[]>([])
const detail = ref<SignoffDetail | null>(null)
const message = ref('')
const messageOk = ref(true)
const showImport = ref(false)
const csvText = ref('展位编号,点位,验收项,凭据类型\n')
const handoverId = ref('1')
const acceptanceNo = ref('')
const fileModal = ref({ mode: '' as '' | 'receive' | 'retransmit', fingerprint: '', filename: '' })

const pendingReturn = computed(
  () => headers.value.filter((header) => header.status !== '已回传').length,
)
const returnedCount = computed(
  () => headers.value.filter((header) => header.status === '已回传').length,
)

function notify(text: string, ok = true) {
  message.value = text
  messageOk.value = ok
}

async function reload() {
  const payload = await listSignoffs()
  headers.value = payload.items
  if (detail.value) {
    const current = headers.value.find((header) => header.id === detail.value?.header.id)
    if (current) await openDetail(current.id)
  }
}

async function openDetail(headerId: number) {
  detail.value = await fetchSignoffDetail(headerId)
  acceptanceNo.value = detail.value.header.接收号
}

async function onImport() {
  try {
    const result = await importChecklist(csvText.value)
    showImport.value = false
    notify(result.reason ?? '导入成功')
    await reload()
    if (typeof result.header === 'object' && result.header) {
      await openDetail(Number((result.header as SignoffHeader).id))
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '导入失败', false)
  }
}

function openFileModal(mode: 'receive' | 'retransmit') {
  if (!detail.value) return
  fileModal.value = {
    mode,
    fingerprint: detail.value.header.文件指纹,
    filename: detail.value.header.文件名,
  }
}

async function onFileSubmit() {
  if (!detail.value) return
  try {
    const action = fileModal.value.mode === 'receive' ? receiveFile : retransmitFile
    const result = await action(
      detail.value.header.id,
      fileModal.value.fingerprint,
      fileModal.value.filename,
    )
    fileModal.value.mode = ''
    notify(result.reason ?? '文件处理成功')
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '文件处理失败', false)
  }
}

async function onSignoffItem(itemId: number) {
  try {
    const result = await signoffItemLine(itemId)
    notify(result.reason ?? '逐项签收成功')
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '签收失败', false)
  }
}

async function onReinspect(itemId: number) {
  try {
    const result = await reinspectItem(itemId)
    notify(result.reason ?? '补验完成')
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '补验失败', false)
  }
}

async function onCompleteReturn() {
  if (!detail.value) return
  try {
    const result = await completeReturn(detail.value.header.id)
    notify(result.reason ?? '整份回传完成')
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '回传未就绪', false)
  }
}

async function onChannelHandover() {
  if (!detail.value) return
  try {
    const result = await channelHandover(detail.value.header.id)
    notify(result.reason ?? '通道交接已办理')
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '通道交接失败', false)
  }
}

async function onPrecheck() {
  try {
    const result = await writeoffPrecheck(Number(handoverId.value), acceptanceNo.value)
    notify(result.ok ? result.reason ?? '前置校验通过' : result.reason ?? '前置校验未通过', result.ok)
  } catch (error) {
    notify(error instanceof Error ? error.message : '前置校验失败', false)
  }
}

async function onWriteoff() {
  try {
    const result = await writeoffHandover(Number(handoverId.value), acceptanceNo.value)
    notify(result.reason ?? '交场核销完成')
    await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '交场核销被拒绝', false)
  }
}

onMounted(reload)
</script>

<style scoped>
.detail-head {
  margin-top: 24px;
  border-top: 2px solid var(--border);
  padding-top: 12px;
}
.selected {
  background: #eff6ff;
}
.writeoff-panel,
.channel-panel {
  margin-top: 20px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
}
.writeoff-panel h3,
.channel-panel h3 {
  margin: 0 0 6px;
  font-size: 15px;
}
.csv-input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px;
  font-family: monospace;
}
.ok-text {
  color: #067647;
}
</style>
