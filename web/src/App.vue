<script setup lang="ts">
// ============================================================
// App.vue — 管理界面壳（antdv-next）
// ConfigProvider 统一配置中文 locale 与深浅色主题（theme.darkAlgorithm）；
// 三个面板用 Tabs + TabPane；子面板操作成功后通过事件联动刷新日志。
// API 依据：npx antdv info ConfigProvider / Tabs / Switch（antdv-next 1.8.3）
// ============================================================
import { computed, ref } from "vue";
import {
  ConfigProvider,
  InputPassword,
  Switch,
  TabPane,
  Tabs,
  theme,
} from "antdv-next";
import zhCN from "antdv-next/locale/zh_CN";
import UploadPanel from "./components/UploadPanel.vue";
import SearchPanel from "./components/SearchPanel.vue";
import LogsPanel from "./components/LogsPanel.vue";
import { getApiKey, setApiKey } from "./api";

const isDark = ref(false);
const apiKey = ref(getApiKey());

// 深浅色算法切换：antdv-next 的 theme.darkAlgorithm / defaultAlgorithm
const themeConfig = computed(() => ({
  algorithm: isDark.value ? theme.darkAlgorithm : theme.defaultAlgorithm,
}));

function onKeyChange(value: string) {
  apiKey.value = value;
  setApiKey(value);
}

const logsPanel = ref<InstanceType<typeof LogsPanel> | null>(null);

// 上传/检索成功后顺带刷新日志面板（日志面板通过 defineExpose 暴露 reload）
function onPanelSucceeded() {
  logsPanel.value?.reload();
}
</script>

<template>
  <ConfigProvider :locale="zhCN" :theme="themeConfig">
    <div class="page-shell" :class="{ dark: isDark }">
      <div class="page-header">
        <h1>agentatlas-rag 管理界面</h1>
        <div class="header-actions">
          <Switch v-model:checked="isDark" size="small">
            <template #checkedChildren>深色</template>
            <template #unCheckedChildren>浅色</template>
          </Switch>
          <span class="hint">API Key（未配置鉴权可留空）</span>
          <InputPassword
            class="key-input"
            placeholder="RAG_API_KEY"
            :value="apiKey"
            visibility-toggle
            @update:value="onKeyChange"
          />
        </div>
      </div>

      <div class="page">
        <!-- 不用 animated：切页动画依赖 rAF，后台标签页会被限流卡在半透明状态 -->
        <Tabs>
          <TabPane key="upload" tab="① 上传向量化">
            <upload-panel @succeeded="onPanelSucceeded" />
          </TabPane>
          <TabPane key="search" tab="② 检索测试">
            <search-panel @succeeded="onPanelSucceeded" />
          </TabPane>
          <TabPane key="logs" tab="③ 分析日志">
            <logs-panel ref="logsPanel" />
          </TabPane>
        </Tabs>
      </div>
    </div>
  </ConfigProvider>
</template>

<style scoped>
.page-shell {
  min-height: 100vh;
  background: #f5f6f8;
  transition: background 0.2s;
}

.page-shell.dark {
  background: #101014;
}
</style>
