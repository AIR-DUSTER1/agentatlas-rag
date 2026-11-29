<script setup lang="ts">
// ============================================================
// UploadPanel.vue — ① 上传文档并向量化（antdv-next）
// 策略下拉联动参数显隐（邻段上下文只对 paragraph_context 有意义）；
// Upload 只负责选文件（beforeUpload 返回 false 阻止自动上传），提交时
// 统一拼 multipart 交给后端 /ui/ingest 解析入库；同名重传按 doc_id 幂等覆盖。
// API 依据：npx antdv info Card/Select/InputNumber/Upload/Table + demo App basic
// ============================================================
import { ref } from "vue";
import {
  Alert,
  Button,
  Card,
  Input,
  InputNumber,
  Select,
  Table,
  TextArea,
  Upload,
  useMessage,
} from "antdv-next";
import type { TableColumnsType, UploadFile } from "antdv-next";
import { uiIngest } from "../api";
import type { IngestDocReport, Strategy } from "../types";

const emit = defineEmits<{ succeeded: [] }>();
// antdv-next 的 useMessage 返回 [消息实例, Holder]；Holder 必须渲染在模板里
const [message, MessageContextHolder] = useMessage();

const collection = ref("docs");
const strategy = ref<Strategy>("fixed");
const size = ref<number>(500);
const overlap = ref<number>(80);
const contextChars = ref<number>(100);
const text = ref("");
const fileList = ref<UploadFile[]>([]);
const loading = ref(false);
const docs = ref<IngestDocReport[]>([]);
const totalChunks = ref<number | null>(null);

const strategyOptions: { label: string; value: Strategy }[] = [
  { label: "固定长度分割", value: "fixed" },
  { label: "按段落分割", value: "paragraph" },
  { label: "按段落 + 前后邻段上下文", value: "paragraph_context" },
];

const docColumns: TableColumnsType<IngestDocReport> = [
  { title: "文档 ID", dataIndex: "id", key: "id" },
  { title: "名称", dataIndex: "name", key: "name" },
  { title: "解析字符数", dataIndex: "chars", key: "chars", width: 110 },
  { title: "块数", dataIndex: "chunks", key: "chunks", width: 80 },
];

async function submit() {
  if (!collection.value.trim()) {
    message.error("请填写集合名");
    return;
  }
  const form = new FormData();
  form.append("collection", collection.value.trim());
  form.append("strategy", strategy.value);
  form.append("size", String(size.value ?? 500));
  form.append("overlap", String(overlap.value ?? 80));
  form.append("context_chars", String(contextChars.value ?? 100));
  if (text.value.trim()) form.append("text", text.value);
  for (const item of fileList.value) {
    // beforeUpload 返回 false 的手动模式下，原始 File 在 originFileObj
    const file = item.originFileObj;
    if (file) form.append("files", file, item.name);
  }
  if (!fileList.value.length && !text.value.trim()) {
    message.error("请选择要上传的文件，或在文本框粘贴内容");
    return;
  }
  loading.value = true;
  try {
    const result = await uiIngest(form);
    docs.value = result.docs;
    totalChunks.value = result.chunks;
    message.success(`入库成功：${result.indexed} 个文档，共切出 ${result.chunks} 块并完成向量化`);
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
  <Card title="上传文档并向量化" size="small">
    <div class="form-row">
      <label class="field">
        <span class="field-label">集合名</span>
        <Input v-model:value="collection" placeholder="如 docs" />
      </label>
      <label class="field">
        <span class="field-label">切块策略</span>
        <Select
          v-model:value="strategy"
          :options="strategyOptions"
          class="strategy-select"
        />
      </label>
      <label class="field field-num">
        <span class="field-label">块大小（字符）</span>
        <InputNumber v-model:value="size" :min="50" :max="4000" style="width: 100%" />
      </label>
      <label class="field field-num">
        <span class="field-label">重叠（字符）</span>
        <InputNumber v-model:value="overlap" :min="0" style="width: 100%" />
      </label>
      <label v-if="strategy === 'paragraph_context'" class="field field-num">
        <span class="field-label">邻段上下文（字符）</span>
        <InputNumber v-model:value="contextChars" :min="0" :max="1000" style="width: 100%" />
      </label>
    </div>

    <div class="upload-row">
      <Upload
        v-model:file-list="fileList"
        multiple
        accept=".txt,.md,.markdown,.log,.pdf,.docx"
        :before-upload="() => false"
      >
        <Button>选择文件</Button>
      </Upload>
      <span class="hint">支持 .txt / .md / .pdf / .docx（可多选）；.doc 请另存为 .docx</span>
    </div>

    <TextArea
      v-model:value="text"
      :rows="4"
      placeholder="或者在这里粘贴文本（作为一个独立文档入库）"
    />

    <div class="submit-row">
      <Button type="primary" :loading="loading" @click="submit">上传并向量化</Button>
      <span class="hint">同名文件重复上传会按 doc_id 幂等覆盖旧块</span>
    </div>

    <template v-if="docs.length">
      <Alert type="success" :bordered="false" class="result-alert">
        共 {{ docs.length }} 个文档、{{ totalChunks }} 块完成向量化
      </Alert>
      <Table :columns="docColumns" :data-source="docs" :pagination="false" size="small" :row-key="(r: IngestDocReport) => r.id" />
    </template>
  </Card>
</template>

<style scoped>
.form-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 14px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 180px;
  flex: 1;
}

.field-num {
  max-width: 160px;
  flex: 0 1 auto;
}

.field-label {
  font-size: 12px;
  opacity: 0.7;
}

.strategy-select {
  min-width: 180px;
}

.upload-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.submit-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
}

.result-alert {
  margin: 14px 0 10px;
}
</style>
