<script setup lang="ts">
// ============================================================
// LogsPanel.vue — ③ 分析日志（antdv-next）
// 分页 + 类型过滤回看每次调用（含 agentatlas 侧的契约调用）的
// 分析元数据；正文与 Key 本就不在日志里（后端白名单保证）。
// expose reload()：父组件在上传/检索成功后联动刷新。
// 分页直接用 Table 内置 pagination（TablePaginationConfig）；
// 单元格定制走 Table 的 #bodyCell 插槽（antdv-next 无 customRender）。
// API 依据：npx antdv info Table/Pagination/Tooltip + dist/table/InternalTable.d.ts
// ============================================================
import { onMounted, ref, watch } from "vue";
import { Button, Card, InputNumber, Select, Table, Tooltip, useMessage } from "antdv-next";
import type { TableColumnsType, TablePaginationConfig } from "antdv-next";
import { uiLogs } from "../api";
import type { LogAction, LogItem } from "../types";

const [message, MessageContextHolder] = useMessage();

const action = ref<LogAction | "">("");
const pageSize = ref<number>(20);
const page = ref(1);
const items = ref<LogItem[]>([]);
const total = ref(0);
const loading = ref(false);

const actionOptions: { label: string; value: LogAction | "" }[] = [
  { label: "全部", value: "" },
  { label: "契约入库", value: "ingest" },
  { label: "契约检索", value: "search" },
  { label: "界面上传", value: "ui_ingest" },
];

const actionLabels: Record<LogAction, string> = {
  ingest: "契约入库",
  search: "契约检索",
  ui_ingest: "界面上传",
};

function formatTs(ts: string): string {
  return ts ? ts.replace("T", " ").slice(0, 19) : "";
}

function strategySummary(row: LogItem): string {
  if (!row.strategy) return "";
  return `${row.strategy} size=${row.size ?? "-"} overlap=${row.overlap ?? "-"} ctx=${row.context_chars ?? "-"}`;
}

function rowText(row: LogItem): string {
  return row.query || row.error;
}

const columns: TableColumnsType = [
  // 列宽预算：固定列合计约 785px，剩余宽度留给「检索词 / 错误」，
  // 长内容单行省略 + Tooltip 全文，避免表格被撑爆或挤成竖排
  { title: "时间", key: "ts", width: 150 },
  { title: "类型", key: "action", width: 82 },
  { title: "状态", key: "status", width: 62 },
  // 默认渲染的列必须带 dataIndex（否则单元格取不到值，曾致集合列空白）
  { title: "集合", dataIndex: "collection", key: "collection", width: 90 },
  { title: "策略 / 参数", key: "strategy", width: 180 },
  { title: "文档", key: "doc_count", width: 52 },
  { title: "块数", key: "chunk_count", width: 52 },
  { title: "字符", key: "char_count", width: 62 },
  { title: "耗时", key: "duration_ms", width: 66 },
  { title: "检索词 / 错误", key: "query" },
];

const paginationConfig = (totalValue: number): TablePaginationConfig => ({
  current: page.value,
  pageSize: pageSize.value,
  total: totalValue,
  showSizeChanger: false,
  onChange: (current: number) => {
    page.value = current;
    load();
  },
});

async function load() {
  loading.value = true;
  try {
    const result = await uiLogs(pageSize.value ?? 20, (page.value - 1) * (pageSize.value ?? 20), action.value);
    items.value = result.items;
    total.value = result.total;
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

// 供父组件调用：上传/检索成功后回到第一页刷新
function reload() {
  page.value = 1;
  load();
}

defineExpose({ reload });

watch(action, () => {
  page.value = 1;
  load();
});

onMounted(load);
</script>

<template>
  <MessageContextHolder />
  <Card title="分析日志" size="small">
    <div class="form-row">
      <span class="field-label">类型</span>
      <Select v-model:value="action" :options="actionOptions" class="action-select" />
      <span class="field-label">每页条数</span>
      <InputNumber v-model:value="pageSize" :min="1" :max="500" class="page-size" />
      <Button @click="load">刷新</Button>
      <span class="hint">需要在服务端配置 LOGS_PG_DSN 才有日志</span>
    </div>

    <Table
      :columns="columns"
      :data-source="items"
      :loading="loading"
      size="small"
      :pagination="paginationConfig(total)"
      :row-key="(r: LogItem) => r.id"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'ts'">{{ formatTs(record.ts) }}</template>
        <template v-else-if="column.key === 'action'">
          {{ actionLabels[record.action as LogAction] ?? record.action }}
        </template>
        <template v-else-if="column.key === 'status'">
          <span :style="{ color: record.status === 'ok' ? '#18a058' : '#d03050' }">
            {{ record.status === "ok" ? "成功" : "失败" }}
          </span>
        </template>
        <template v-else-if="column.key === 'strategy'">{{ strategySummary(record) }}</template>
        <template v-else-if="column.key === 'doc_count'">{{ record.doc_count ?? 0 }}</template>
        <template v-else-if="column.key === 'chunk_count'">{{ record.chunk_count ?? 0 }}</template>
        <template v-else-if="column.key === 'char_count'">{{ record.char_count ?? 0 }}</template>
        <template v-else-if="column.key === 'duration_ms'">{{ record.duration_ms }}ms</template>
        <template v-else-if="column.key === 'query'">
          <span v-if="rowText(record)" class="cell-ellipsis">
            <Tooltip
              v-if="rowText(record).length > 40"
              :title="rowText(record)"
              :overlay-style="{ maxWidth: '480px' }"
            >
              <span>{{ rowText(record) }}</span>
            </Tooltip>
            <span v-else>{{ rowText(record) }}</span>
          </span>
        </template>
      </template>
    </Table>
  </Card>
</template>

<style scoped>
.form-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.action-select {
  width: 130px;
}

.page-size {
  width: 100px;
}

.field-label {
  font-size: 12px;
  opacity: 0.7;
}

/* 长文本单行省略：宽度由表格列剩余空间决定，配合 Tooltip 看全文 */
.cell-ellipsis {
  display: block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
