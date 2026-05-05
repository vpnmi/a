<script lang="ts">
	import { WEBUI_NAME } from '$lib/stores';
	import { getContext } from 'svelte';

	const i18n = getContext('i18n');
</script>

<div id="tab-about" class="flex flex-col h-full justify-between space-y-3 text-sm mb-6">
	<div class=" space-y-3 overflow-y-scroll max-h-[28rem] md:max-h-full">
		<div>
			<div class=" mb-2.5 text-sm font-medium">
				关于 {$WEBUI_NAME}
			</div>
			<div class=" text-xs text-gray-700 dark:text-gray-200 leading-relaxed space-y-2">
				<p>
					<strong>特价 API</strong> — 多平台 AI 对话服务，集成 Grok / Claude / Gemini / OpenAI 等主流大模型，按平台订阅 + 激活码计费。
				</p>
				<p>
					账号问题 / 充值 / 售后请前往
					<a href="/my" class="underline text-indigo-500">我的余额</a>，或淘宝/爱发电购买激活码后进入
					<a href="/signup" class="underline text-indigo-500">注册页</a> 一键开通。
				</p>
			</div>
		</div>
	</div>
</div>
