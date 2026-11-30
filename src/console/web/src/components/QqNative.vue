<script setup lang="ts">
// Private-chat media library and image-caption settings.
import { ref, computed, onMounted } from 'vue'
import {
  ab, fetchMedia, uploadMedia, setMediaEmotion, deleteMedia, mediaUrl,
  availableModel, providerList, type AbProvider, type MediaItem,
} from '../api'
import { askToken } from '../confirm'
import { toast } from '../toast'
import Card from './Card.vue'
import Badge from './Badge.vue'
import Btn from './Btn.vue'
import Field from './Field.vue'
import Icon from './Icon.vue'

const MAX_BYTES = 8 * 1024 * 1024
const EXT_OK = /\.(png|jpe?g|gif|webp)$/i

const stickers = ref<MediaItem[]>([])
const images = ref<MediaItem[]>([])
const loading = ref(false)
const listErr = ref('')
const captionId = ref('')
const captionDraft = ref('')
const savingCaption = ref(false)
const brains = ref<AbProvider[]>([])
const uploading = ref('')
const tagEdit = ref('')
const busyName = ref('')

const stickerCount = computed(() => stickers.value.length)
const imageCount = computed(() => images.value.length)
const captionDirty = computed(() => captionDraft.value !== captionId.value)

const load = async () => {
  loading.value = true
  const [st, im, cfg, provs] = await Promise.allSettled([
    fetchMedia('stickers'), fetchMedia('images'),
    ab.get<any>('config-profiles/default'), ab.get<AbProvider[] | { providers?: AbProvider[] }>('providers'),
  ])
  stickers.value = st.status === 'fulfilled' ? st.value : []
  images.value = im.status === 'fulfilled' ? im.value : []
  listErr.value = st.status === 'rejected' ? (st.reason as Error).message
    : im.status === 'rejected' ? (im.reason as Error).message : ''
  if (cfg.status === 'fulfilled') {
    const raw = cfg.value && typeof cfg.value === 'object' && 'config' in cfg.value ? cfg.value.config : cfg.value
    captionId.value = String(raw?.provider_settings?.default_image_caption_provider_id || '')
    captionDraft.value = captionId.value
  }
  if (provs.status === 'fulfilled') {
    brains.value = providerList(provs.value).filter(p => availableModel(p, 'openai_chat_completion'))
  }
  loading.value = false
}

const onPicked = async (kind: 'stickers' | 'images', ev: Event) => {
  const input = ev.target as HTMLInputElement
  const files = input.files
  if (!files?.length) return
  for (const file of Array.from(files)) {
    if (!EXT_OK.test(file.name)) { toast.bad(`${file.name}：只支持 png / jpg / gif / webp`); continue }
    if (file.size > MAX_BYTES) { toast.bad(`${file.name}：超过 8 MB`); continue }
    uploading.value = kind + file.name
    try {
      const item = await uploadMedia(kind, file, kind === 'stickers' ? tagEdit.value : '')
      if (kind === 'stickers') stickers.value = [item, ...stickers.value]
      else images.value = [item, ...images.value]
      toast.ok(`${file.name} 已入库`)
    } catch (e) { toast.bad(`${file.name} 没传上去：${(e as Error).message}`) }
  }
  input.value = ''                                  // 同一张图还能再传一次
  uploading.value = ''
}

const saveTag = async (item: MediaItem) => {
  busyName.value = item.name
  try {
    await setMediaEmotion('stickers', item.name, item.emotion)
    toast.ok(`「${item.name}」的标签已保存`)
  } catch (e) { toast.bad('标签没存上：' + (e as Error).message) }
  busyName.value = ''
}

const removeMedia = async (kind: 'stickers' | 'images', item: MediaItem) => {
  const token = await askToken(`删除素材「${item.name}」？`, { danger: true, okText: '删除' })
  if (token === null) return
  busyName.value = item.name
  try {
    await deleteMedia(kind, item.name, token)
    if (kind === 'stickers') stickers.value = stickers.value.filter(x => x.name !== item.name)
    else images.value = images.value.filter(x => x.name !== item.name)
    toast.ok('已删除')
  } catch (e) { toast.bad('删除失败：' + (e as Error).message) }
  busyName.value = ''
}

const saveCaption = async () => {
  const id = captionDraft.value
  const model = brains.value.find(p => p.id === id)
  if (id && !model) return
  const token = await askToken(model ? `QQ 主号发来的图片可能发给「${id}」的服务端 ${model.api_base}。` : '停用专用识图模型？', { okText: '保存识图设置' })
  if (token === null) return
  savingCaption.value = true
  try {
    await ab.send('PUT', 'config-profiles/default', {
      provider_settings: { default_image_caption_provider_id: id },
      expected_models: model ? { [id]: model.api_base } : {},
    }, token)
    captionId.value = id
    toast.ok(id ? '识图提供方已保存' : '已清空识图提供方')
  } catch (e) { toast.bad('保存失败：' + (e as Error).message) }
  savingCaption.value = false
}

const fmtKB = (n: number) => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'

onMounted(load)
</script>

<template>
  <section data-testid="qq-native">
    <div class="sec-t"><Icon name="wave" :size="15" />QQ 互动与素材</div>

    <Card class="ready" variant="tint">
      <div class="caps">
        <span class="cap-chip">发文字 / 分段 / 引用</span>
        <span class="cap-chip" :class="{ ok: stickerCount > 0 }">表情包素材 {{ stickerCount }} 张</span>
        <span class="cap-chip" :class="{ ok: imageCount > 0 }">相册图片 {{ imageCount }} 张</span>
      </div>
      <p class="hint">发文字、分段、引用是中枢自带的能力；贴表情、戳一戳、表情包、点赞由「QQ 原生互动」插件提供，只在主号私聊里生效。</p>
    </Card>

    <div v-if="listErr" class="eb"><b>{{ listErr }}</b> <Btn @click="load">重试</Btn></div>

    <div class="duo">
      <Card class="lib">
        <div class="row1"><b>表情包素材库</b>
          <label class="up">
            <input type="file" accept=".png,.jpg,.jpeg,.gif,.webp" multiple class="file"
                   aria-label="上传表情包" @change="onPicked('stickers', $event)" />
            <Btn variant="primary"><Icon name="plus" :size="13" />上传</Btn>
          </label>
        </div>
        <div class="tagrow">
          <Field label="上传时打的情绪标签（可选）" v-model="tagEdit" placeholder="例如 委屈 / 摸鱼 / 晚安" />
        </div>
        <p v-if="loading && !stickers.length" class="none">素材库加载中…</p>
        <p v-else-if="!stickers.length" class="none">表情包素材库还是空的——传几张图上来，伴生体就能按情绪随机发一张；没图时它会退回 QQ 自带小黄脸。</p>
        <div v-else class="grid">
          <div v-for="s in stickers" :key="s.name" class="cell">
            <img :src="mediaUrl('stickers', s.name)" :alt="s.name" loading="lazy" />
            <input v-model="s.emotion" class="tag-in" :aria-label="`「${s.name}」的情绪标签`" placeholder="情绪标签" @keydown.enter="saveTag(s)" />
            <div class="cell-acts">
              <Btn :disabled="busyName === s.name" @click="saveTag(s)">存标签</Btn>
              <Btn variant="danger" :loading="busyName === s.name" @click="removeMedia('stickers', s)">删</Btn>
            </div>
          </div>
        </div>
      </Card>

      <Card class="lib">
        <div class="row1"><b>本机相册（发图）</b>
          <label class="up">
            <input type="file" accept=".png,.jpg,.jpeg,.gif,.webp" multiple class="file"
                   aria-label="上传相册图片" @change="onPicked('images', $event)" />
            <Btn variant="primary"><Icon name="plus" :size="13" />上传</Btn>
          </label>
        </div>
        <p v-if="loading && !images.length" class="none">相册加载中…</p>
        <p v-else-if="!images.length" class="none">相册还是空的——传图上来后，伴生体可以按文件名把图发给主人。</p>
        <div v-else class="grid">
          <div v-for="g in images" :key="g.name" class="cell">
            <img :src="mediaUrl('images', g.name)" :alt="g.name" loading="lazy" />
            <div class="meta">{{ fmtKB(g.size) }}</div>
            <div class="cell-acts">
              <Btn variant="danger" :loading="busyName === g.name" @click="removeMedia('images', g)">删</Btn>
            </div>
          </div>
        </div>
      </Card>
    </div>

    <div class="duo">
      <Card class="caption">
        <div class="row1"><b>识图能力（看到主人发来的图）</b>
          <Badge :tone="captionId ? 'ok' : 'mute'">{{ captionId ? '已配置' : '未配置' }}</Badge>
        </div>
        <p class="hint">主人发来图片时，由这个「大脑」先看懂图里的内容再回复。选一个支持视觉模型的服务商；不选则收到图片时只按文字理解。</p>
        <div class="cap-row">
          <select v-model="captionDraft" class="sel" aria-label="识图提供方">
            <option value="">（不使用识图）</option>
            <option v-if="captionId && !brains.some(p => p.id === captionId)" :value="captionId" disabled>{{ captionId }} · 不可用</option>
            <option v-for="p in brains" :key="p.id" :value="p.id">{{ p.id }}</option>
          </select>
          <Btn variant="primary" :loading="savingCaption" :disabled="!captionDirty" @click="saveCaption">保存</Btn>
        </div>
      </Card>
    </div>
  </section>
</template>

<style scoped>
.sec-t { display: flex; align-items: center; gap: 7px; font-size: var(--fs-2); font-weight: 700; color: var(--text-dim); margin: var(--sp-2) 0 var(--sp-3); }
.ready { display: flex; flex-direction: column; gap: var(--sp-2); }
.caps { display: flex; gap: var(--sp-2); flex-wrap: wrap; }
.cap-chip {
  display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px;
  background: var(--surface-2); border: 1px solid var(--line); border-radius: 999px;
  font-size: var(--fs-1); color: var(--text-dim);
}
.cap-chip.ok { border-color: var(--ok-line); color: var(--ok); }
.hint { color: var(--text-faint); font-size: var(--fs-1); line-height: 1.6; margin: 0; }
.duo { display: grid; grid-template-columns: 1fr 1fr; gap: var(--sp-3); margin-top: var(--sp-3); }
@media (max-width: 820px) { .duo { grid-template-columns: 1fr; } }
.lib { display: flex; flex-direction: column; gap: var(--sp-2); }
.row1 { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); flex-wrap: wrap; }
.row1 b { font-size: var(--fs-2); color: var(--text); }
.up { position: relative; display: inline-flex; cursor: pointer; }
.up .file { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
.up .file:focus-visible + .btn { outline: 2px solid var(--accent-main); }
.tagrow { margin: 0 0 var(--sp-1); }
.none { color: var(--text-faint); font-size: var(--fs-1); line-height: 1.7; margin: 0; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(132px, 1fr)); gap: var(--sp-2); }
.cell {
  display: flex; flex-direction: column; gap: 6px; padding: 8px;
  background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--r-s);
}
.cell img { width: 100%; height: 92px; object-fit: cover; border-radius: var(--r-s); background: var(--surface-solid); }
.tag-in {
  width: 100%; background: var(--surface-solid); color: var(--text); border: 1px solid var(--line);
  border-radius: var(--r-s); padding: 5px 8px; font-size: var(--fs-0); font-family: inherit;
}
.tag-in:focus { border-color: var(--accent-main); outline: none; }
.cell-acts { display: flex; gap: 4px; }
.meta { font-size: var(--fs-0); color: var(--text-faint); }
.caption { display: flex; flex-direction: column; gap: var(--sp-2); }
.cap-row { display: flex; gap: var(--sp-2); align-items: center; }
.sel {
  flex: 1; min-width: 0; background: var(--surface-2); color: var(--text);
  border: 1px solid transparent; border-radius: var(--r-s); padding: 9px 12px;
  font-size: var(--fs-2); font-family: inherit;
}
.sel:focus { background: var(--surface-solid); border-color: rgba(59, 150, 212, 0.45); outline: none; }
.eb { color: var(--bad); display: flex; align-items: center; gap: var(--sp-2); margin: var(--sp-2) 0; }
</style>
