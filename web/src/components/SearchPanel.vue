<script setup lang="ts">
// ============================================================
// SearchPanel.vue — ② 检索测试（antdv-next）
// 直调契约 /search（后端契约端点零改动）；score 为余弦相似度，
// 后端已降序返回。检索成功后联动刷新日志面板。
// API 依据：npx antdv info Table/Input/InputNumber（antdv-next 1.8.3）
// ============================================================
import { ref } from "vue";
import { Button, Card, Input, InputNumber, Table, useMessage } from "antdv-next";
import type { TableColumnsType } from "antdv-next";
import { search } from "../api";
import type { Hit } from "../types";

const emit = defineEmits<{ succeeded: [] }>();
const [message, MessageContextHolder] = useMessage();

const collection = ref("docs");
const query = ref("");
const topK = ref<number>(5);
const hits = ref<Hit[]>([]);
const loading = ref(false);

const hitColumns: TableColumnsType = [
  // dataIndex 必须写：Table 的 #bodyCell 里 text 由 dataIndex 补齐，只写 key 会拿到 undefined（曾致分数显示 NaN）
  { title: "分数", dataIndex: "score", key: "score", width: 100 },
  { title: "名称", dataIndex: "name", key: "name", width: 160 },
  { title: "来源", dataIndex: "source", key: "source", width: 160 },
  { title: "文本", dataIndex: "text", key: "text" },
];

async function run() {
  if (!collection.value.trim() || !query.value.trim()) {
    message.error("请填写集合名和检索词");
    return;
  }
  loading.value = true;
  try {
    const result = await search(collection.value.trim(), query.value.trim(), topK.value ?? 5);
    hits.value = result.hits;
    message.success(`召回 ${result.hits.length} 条（分数为余弦相似度，越大越相关）`);
    emit("succeeded");
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <MessageContextHolder />
  <Card title="检索测试" size="small">
    <div class="form-row">
      <label class="field">
        <span class="field-label">集合名</span>
        <Input v-model:value="collection" placeholder="如 docs" @press-enter="run" />
      </label>
      <label class="field field-grow">
        <span class="field-label">检索词</span>
        <Input v-model:value="query" placeholder="输入要检索的内容，回车或点按钮" @press-enter="run" />
      </label>
      <label class="field field-num">
        <span class="field-label">topK</span>
        <InputNumber v-model:value="topK" :min="1" :max="50" style="width: 100%" @press-enter="run" />
      </label>
      <Button type="primary" :loading="loading" @click="run">检索</Button>
    </div>

    <Table
      v-if="hits.length"
      :columns="hitColumns"
      :data-source="hits"
      :pagination="false"
      size="small"
      :row-key="(r: Hit) => r.name + r.text.slice(0, 16)"
    >
      <template #bodyCell="{ column, text }">
        <template v-if="column.key === 'score'">{{ Number(text).toFixed(4) }}</template>
      </template>
    </Table>
  </Card>
</template>

<style scoped>
.form-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 140px;
}

.field-grow {
  flex: 1;
  min-width: 240px;
}

.field-num {
  max-width: 100px;
}
</style>
