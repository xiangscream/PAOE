<script setup lang="ts">
import { computed, ref } from 'vue'
import ChatIcon from 'ui/components/ChatIcon.vue'
import ChatView from 'ui/components/ChatView.vue'
import TeamPanel from 'ui/components/TeamPanel.vue'

interface Seat {
  home_id: string
  label?: string
  state?: string
  presence?: string
  next_action?: string
  activity?: string
}

const props = defineProps<{
  project: string
  initialRoom: string
  sourceVault: string
  localProjectAvailable?: boolean
  transportKeyImage?: string
  shellImage?: string
  avatarImages?: Record<string, string>
  returnToProject: (vault: string) => void
  openMemberTodo?: (home: string, detail?:string) => void
  openRoomIndex?: (projectId: string, indexPath: string) => void
  eventUrl: (roomId: string, cursor: number) => string
  streamFactory?: (url: string) => any
}>()
const emit = defineEmits<{
  (event: 'new-discussion'): void
  (event: 'room-selected', id: string): void
}>()
const chatRef = ref<InstanceType<typeof ChatView> | null>(null)
const boardMode = ref(Boolean(props.initialRoom))
const pickingRoom = ref(!props.initialRoom)
const boardView = ref<'seats' | 'plan' | 'index'>('seats')
const roomId = ref(props.initialRoom)
const originProject = ref(String(props.project || '').trim())
const scopeProject = ref(originProject.value)
const originVault = ref(props.sourceVault)
const canReturnToProject = computed(() => Boolean(originVault.value || props.localProjectAvailable))
const returnProjectTitle = computed(() => originProject.value ? `返回 ${originProject.value} 项目面板` : '返回项目面板')

function onRoom(id: string) {
  if (roomId.value !== id) boardView.value = 'seats'
  roomId.value = id
  emit('room-selected', id)
}

function selectRoom(id: string, sourceVault = '', sourceProject = '') {
  pickingRoom.value = false
  boardView.value = 'seats'
  originVault.value = sourceVault
  originProject.value = String(sourceProject || '').trim()
  scopeProject.value = originProject.value
  roomId.value = id
  boardMode.value = true
  return chatRef.value?.openEmbeddedRoom(id, originProject.value)
}

function openDirect(sourceVault = '', sourceProject = '') {
  pickingRoom.value = true
  boardView.value = 'seats'
  originVault.value = sourceVault
  originProject.value = sourceProject
  scopeProject.value = ''
  boardMode.value = false
  return chatRef.value?.openEmbeddedDirect()
}

function participants(members: Seat[] = []) {
  return members.filter(member => member.state === 'participant' && member.home_id !== 'human')
}

function seatTrays(members: Seat[] = []) {
  const seats = participants(members)
  const trays: (Seat | undefined)[][] = []
  for (let i = 0; i < seats.length; i += 6) {
    trays.push(Array.from({ length: 6 }, (_, slot) => seats[i + slot]))
  }
  return trays
}

function status(seat: Seat) {
  return seat.presence === 'online' ? '在房' : seat.presence === 'offline' ? '离线' : '状态未知'
}

function hasDistinctGoal(room: { title?: string; context?: { goal?: string } } | null) {
  const goal = room?.context?.goal?.trim()
  return !!goal && goal !== (room?.title || 'CAT 任务房').trim()
}

function formatCount(value: number) {
  return String(Math.max(0, value)).padStart(2, '0')
}

function hasPendingTeamAction(room: any) {
  if (room?.pendingPlan && !room?.team) return true
  const team = room?.team
  if (!team || team.accepted || team.owner_acceptance) return false
  return Object.values(team.roles || {}).some((entry: any) => entry?.role && entry.approved !== true)
}

function onOpenIndex(room: any) {
  const indexPath = String(room?.context?.index_path || '').trim()
  if (!indexPath) return
  if (props.openRoomIndex) {
    props.openRoomIndex(String(room?.context?.project_id || originProject.value || '').trim(), indexPath)
    return
  }
  boardView.value = boardView.value === 'index' ? 'seats' : 'index'
}

function onMemberAvatar(homeId: string) {
  if (props.openMemberTodo && homeId && homeId !== 'human') {
    props.openMemberTodo(homeId)
  }
}

defineExpose({ selectRoom, openDirect })
</script>

<template>
  <div class="paoe-deck paos-cat-panel" :class="{ 'paoe-cat-panel-board': boardMode }"
    :style="{
      '--cat-key-image': transportKeyImage ? 'url(' + JSON.stringify(transportKeyImage) + ')' : undefined,
      '--cat-shell-image': shellImage ? 'url(' + JSON.stringify(shellImage) + ')' : undefined,
    }">
    <div class="paoe-cat-body" :class="{ 'paoe-cat-body-board': boardMode }">
      <ChatView
        ref="chatRef"
        :project="scopeProject"
        :initial-room="props.initialRoom"
        :event-url="props.eventUrl"
        :stream-factory="props.streamFactory"
        :embedded-avatars="avatarImages"
        :board-mode="boardMode"
        :can-return-project="canReturnToProject"
        :return-project-title="returnProjectTitle"
        :open-member-todo="props.openMemberTodo"
        embedded
        @new-discussion="emit('new-discussion')"
        @board="boardMode = true"
        @return-project="returnToProject(originVault)"
        @room-picked="() => { if (pickingRoom) { pickingRoom = false; boardMode = true; boardView = 'seats' } }"
        @room-selected="onRoom"
      >
        <template #room-board="{ room, people, online, nameOf, canonicalHomeOf, cardTaskLine, indexHtml, ownershipLabel, reviews, teamActionBusy, teamActionName, teamActionOutcome, onTeamConfirm, onTeamReview, onOpenPlan, planReady, planReview, planInput }">
          <header class="paoe-glass paoe-cat-display">
            <div><small>SYSTEM / CAT</small><h1>{{ room?.title || 'CAT 任务房' }}</h1></div>
            <div v-if="room?.loaded" class="paoe-presence-display">
              <div class="paoe-presence-meters" aria-hidden="true">
                <span v-for="seat in participants(room.members).slice(0, 4)" :key="seat.home_id" :data-presence="seat.presence"></span>
              </div>
              <div class="paoe-presence-count">
                <strong class="paoe-readout">{{ formatCount(online) }} / {{ formatCount(participants(room.members).length) }}</strong>
                <small>在房 / 已登记</small>
              </div>
            </div>
          </header>
          <div class="paoe-cat-grid">
            <aside class="paoe-cat-tools">
              <section v-if="room?.loaded" class="paoe-well paoe-cat-work" aria-label="房间说明">
                <div class="paoe-paper paoe-cat-brief">
                  <p v-if="hasDistinctGoal(room)">{{ room.context.goal }}</p>
                  <div class="paoe-cat-brief-meta">
                    <small v-if="ownershipLabel" data-testid="board-room-ownership">{{ ownershipLabel }}</small>
                    <small v-if="room.ownerId" :title="nameOf(room.ownerId)">负责人 · {{ room.ownerId }}</small>
                  </div>
                </div>
                <button v-if="room.context?.index_path" type="button" class="paoe-key paoe-cat-file"
                  :aria-expanded="!openRoomIndex ? boardView === 'index' : undefined"
                  aria-label="房间 INDEX" title="打开房间 INDEX"
                  @click="onOpenIndex(room)">
                  <span>房间 INDEX</span>
                  <span class="paoe-cap-icon"><ChatIcon name="arrow-up-right" /></span>
                </button>
                <button type="button" class="paoe-key paoe-cat-file"
                  data-testid="board-plan-toggle"
                  :aria-pressed="boardView === 'plan'"
                  :aria-label="boardView === 'plan' ? '返回参与者' : '计划与分工'"
                  @click="boardView = boardView === 'plan' ? 'seats' : 'plan'">
                  <span class="paoe-cat-file-label">
                    <span>{{ boardView === 'plan' ? '返回参与者' : '计划与分工' }}</span>
                    <em v-if="boardView !== 'plan' && hasPendingTeamAction(room)" class="paoe-plan-dot" aria-label="待处理"></em>
                  </span>
                  <span class="paoe-cap-icon"><ChatIcon :name="boardView === 'plan' ? 'back' : 'arrow-right'" /></span>
                </button>
              </section>
              <nav class="paoe-cat-keys" aria-label="CAT 导航">
                <button v-if="canReturnToProject" type="button" class="paoe-key paoe-key-light"
                  aria-label="返回项目" :title="returnProjectTitle" @click="returnToProject(originVault)">
                  <ChatIcon name="back" />
                </button>
                <button type="button" class="paoe-key paoe-key-dark" aria-label="打开聊天室" title="打开聊天室" @click="boardMode = false">
                  <ChatIcon name="room" />
                </button>
              </nav>
            </aside>
            <section class="paoe-cat-stations" :aria-label="boardView === 'plan' ? '计划与分工' : boardView === 'index' ? '房间 INDEX' : '协作席位'">
              <template v-if="boardView === 'plan'">
                <div class="paoe-paper paoe-cat-plan-sheet" data-testid="board-plan-sheet">
                  <header class="paoe-sheet-head">
                    <h2>计划与分工</h2>
                    <small v-if="ownershipLabel">{{ ownershipLabel }}</small>
                  </header>
                  <div v-if="hasDistinctGoal(room)" class="paoe-sheet-section">
                    <h3>当前任务</h3>
                    <p>{{ room.context.goal }}</p>
                  </div>
                  <TeamPanel
                    v-if="room?.team"
                    class="paoe-board-team-panel"
                    :team="room.team"
                    :cards="room.cards"
                    :people="people"
                    :room="room.id"
                    :readTo="room.cursor"
                    :reviews="reviews"
                    :open="true"
                    :actionBusy="teamActionBusy"
                    :actionName="teamActionName"
                    :actionOutcome="teamActionOutcome"
                    @confirm="onTeamConfirm"
                    @review="onTeamReview"
                  />
                  <section v-else-if="room?.pendingPlan" class="paoe-board-pending-plan" data-testid="board-pending-plan">
                    <h3>待确认计划</h3>
                    <p><strong>{{ room.pendingPlan.plan?.title || room.pendingPlan.plan?.task || '未命名计划' }}</strong></p>
                    <div class="paoe-plan-review">
                      <small v-if="planReview(room.pendingPlan.plan)?.status === 'loading'">正在读取本次审阅内容…</small>
                      <small v-else-if="planReview(room.pendingPlan.plan)?.status === 'error'" role="alert">
                        审阅失败：{{ planReview(room.pendingPlan.plan).error }}
                        <button type="button" class="paoe-link" @click="onTeamReview({ action: 'open-plan', input: planInput(room.pendingPlan.plan), force: true })">重试</button>
                      </small>
                      <pre v-else-if="planReady(room.pendingPlan.plan) && planReview(room.pendingPlan.plan).explanation">{{ planReview(room.pendingPlan.plan).explanation }}</pre>
                    </div>
                    <button type="button" class="paoe-key paoe-key-dark paoe-inline-action"
                      :disabled="!!teamActionBusy || !planReady(room.pendingPlan.plan)"
                      data-testid="board-btn-open-plan"
                      @click="onOpenPlan()">
                      {{ teamActionBusy === 'open-plan' ? '提交中…' : '通过计划并建房' }}
                    </button>
                  </section>
                  <p v-else-if="room?.teamError" class="paoe-sheet-error" role="alert">{{ room.teamError }}</p>
                  <div v-else class="paoe-sheet-section">
                    <h3>成员分工</h3>
                    <ul v-if="participants(room?.members).length" class="paoe-sheet-roster">
                      <li v-for="seat in participants(room?.members)" :key="seat.home_id">
                        <strong>{{ nameOf(seat.home_id) }}</strong>
                        <span>{{ room?.cards?.[seat.home_id]?.role?.duty || cardTaskLine(room?.cards?.[seat.home_id], false) || status(seat) }}</span>
                      </li>
                    </ul>
                    <p v-else>当前为普通协作房，暂无正式团队计划。</p>
                  </div>
                </div>
              </template>
              <template v-else-if="boardView === 'index'">
                <div class="paoe-paper paoe-cat-index-sheet" data-testid="board-index-sheet">
                  <header class="paoe-sheet-head">
                    <h2>房间 INDEX</h2>
                    <button type="button" class="paoe-link" @click="boardView = 'seats'">‹ 返回参与者</button>
                  </header>
                  <div v-if="indexHtml" class="index-markdown" v-html="indexHtml"></div>
                  <p v-else-if="room?.indexError" role="alert">{{ room.indexError }}</p>
                  <p v-else role="status">正在读取房间 INDEX…</p>
                </div>
              </template>
              <template v-else>
                <p v-if="!room?.loaded">{{ room?.feedback || '读取房间…' }}</p>
                <p v-else-if="!participants(room.members).length">暂无协作成员。</p>
                <div v-for="tray in seatTrays(room?.members)" :key="tray[0]?.home_id" class="paoe-cat-tray">
                  <template v-for="(seat, slot) in tray" :key="seat?.home_id ?? slot">
                    <article v-if="seat" class="paoe-cat-seat">
                      <button type="button" class="seat" data-testid="seat-avatar-btn"
                        @click="props.openMemberTodo?.(canonicalHomeOf(seat.home_id),room?.cards?.[seat.home_id]?.role?.duty||seat.label||nameOf(seat.home_id))">
                        <strong>{{seat.home_id}}</strong>
                        <span>{{seat.label || seat.home_id || '参与者'}}</span>
                        <small>{{status(seat)}}</small>
                      </button>
                    </article>
                    <div v-else class="paoe-cat-seat-empty" aria-hidden="true"></div>
                  </template>
                </div>
              </template>
            </section>
          </div>
        </template>
      </ChatView>
    </div>
  </div>
</template>

<style scoped>
.paos-cat-panel {
  --cat-gutter:clamp(14px,2vw,22px);
  --paoe-vfd-dot-pitch:3px;
  --paoe-vfd-dots:radial-gradient(circle at 1.5px 1.5px,#8adbf013 .7px,#07101500 1.2px) 0 0 / 3px 3px;
  height:100%;
  min-height:0;
  padding:var(--cat-gutter) var(--cat-gutter) 12px;
  display:flex;
  flex-direction:column;
  overflow:auto;
  border-color:#ada398;
  background:var(--cat-shell-image,none) 0 0 / 128px repeat, #ede8e0;
  box-shadow:inset 0 2px #fffaf2,inset 0 -3px #b2a89b;
}
.paoe-cat-panel-board {min-height:0}
.paos-cat-panel:not(.paoe-cat-panel-board) {height:calc(100% - 8px);overflow:visible}
.paoe-cat-body {flex:1;min-height:0;overflow:visible}
.paoe-cat-body-board {display:flex;flex-direction:column;min-height:min-content}
.paoe-deck .paoe-cat-display {
  display:flex;
  align-items:center;
  justify-content:space-between;
  gap:12px;
  margin-bottom:12px;
}
.paoe-deck .paoe-cat-display h1 {
  margin-top:3px;
  color:#d1edf0;
  font-size:clamp(22px,2.4cqi,32px);
  line-height:1.18;
  overflow-wrap:anywhere;
}
.paoe-deck .paoe-cat-display h1,
.paoe-deck .paoe-presence-count .paoe-readout {
  mask:radial-gradient(circle at 1.5px 1.5px,#000 0 .84px,#0000 1.25px) 0 0 / 3px 3px;
}
.paoe-presence-display {display:flex;align-items:center;gap:clamp(10px,2cqi,24px);flex:none}
.paoe-presence-count {padding-left:14px;border-left:1px solid #70abb02b}
.paoe-presence-count .paoe-readout {font-size:clamp(18px,2.4cqi,26px);font-weight:700}
.paoe-presence-meters {display:flex;gap:7px}
.paoe-presence-meters span {
  width:clamp(9px,1.7cqi,23px);
  height:24px;
  color:#a2e3ea;
  background:repeating-linear-gradient(to bottom,currentColor 0 3px,transparent 3px 6px);
  opacity:.15;
}
.paoe-presence-meters span:nth-child(2) {color:#e9a8bd}
.paoe-presence-meters span:nth-child(3) {color:#cfbeed}
.paoe-presence-meters span[data-presence=online] {opacity:.85;filter:drop-shadow(0 0 4px currentColor)}
.paoe-cat-grid {
  flex:1;
  display:grid;
  grid-template-columns:minmax(204px,1fr) minmax(0,2.75fr);
  gap:clamp(12px,1.4cqi,16px);
  padding-bottom:9px;
}
.paoe-cat-tools {display:flex;flex-direction:column;min-width:0;gap:12px;overflow-wrap:anywhere}
.paoe-deck .paoe-cat-work {display:grid;gap:10px;padding:12px;border-radius:8px}
.paoe-deck .paoe-cat-brief {
  min-height:112px;
  padding:11px 13px;
  background:linear-gradient(#ece6db,#f9f6ef 20%,#f4f0e7);
  box-shadow:inset 0 2px 4px #4e3a2926,0 1px #fffaf2;
}
.paoe-cat-brief p:first-child {margin-top:0}
.paoe-cat-brief-meta {display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:8px}
.paoe-cat-brief small {color:#675d54;font-size:12px}
.paoe-deck .paoe-cat-file {
  display:flex;align-items:center;justify-content:space-between;gap:8px;
  min-height:42px;width:100%;padding:4px 5px 4px 12px;text-align:left;
  border:1px solid #b5aa9b;border-radius:4px;
  background:linear-gradient(#ece5d9,#ddd4c5);
  color:#2b2520;
  box-shadow:inset 0 1px #faf5ec,0 1px 2px #3c2f2329;
}
.paoe-deck .paoe-cat-file:hover {background:linear-gradient(#f2ece2,#e4dccf)}
.paoe-deck .paoe-cat-file[aria-pressed=true] {
  background:linear-gradient(#e0d8cb,#d4cab9);
  box-shadow:inset 0 1px 2px #3c2f2338;
}
.paoe-cat-file-label {display:inline-flex;align-items:center;gap:6px;min-width:0}
.paoe-plan-dot {
  width:7px;height:7px;border-radius:50%;background:#b47923;flex:none;
}
.paoe-cap-icon {
  display:grid;place-items:center;
  width:30px;height:30px;flex:none;
  border:1px solid #aba092;border-radius:3px;
  background:linear-gradient(#e2dbd0,#d2c8ba);
  color:#2d2721;
  box-shadow:inset 0 1px #f8f3eb;
}
.paoe-cap-icon .icon {width:15px;height:15px}
.paoe-cat-keys {
  display:flex;gap:4px;align-self:flex-start;margin-top:auto;
  position:sticky;bottom:9px;z-index:1;transform:translateY(12px);
  padding:3px 3px 0;background:#25221f;border-radius:2px;
  box-shadow:0 0 0 1px #70675b,inset 0 1px 2px #090807;
}
.paoe-deck .paoe-cat-keys .paoe-key-dark,
.paos-cat-panel :deep(.cat-embedded :is(.header-actions button,.chat-back-key)) {
  display:grid;place-items:center;
  color:#f3ede2;
  border:1px solid #5a544e;border-radius:2px;
  background:var(--cat-key-image,linear-gradient(#464440,#2c2a27)) center / 100% 100% no-repeat;
  box-shadow:inset 0 1px #eee0c527,0 2px 1px #14121076;
}
.paoe-deck .paoe-cat-keys .paoe-key-light,
.paos-cat-panel :deep(.cat-embedded .chat-return-key) {
  display:grid;place-items:center;
  color:#25201c;
  border:1px solid #8a8176;border-radius:2px;
  background:linear-gradient(#cbc3b8,#b2a99e 58%,#a2998e);
  box-shadow:inset 0 1px #f3eee6aa,0 2px 1px #14121066;
}
.paoe-deck .paoe-cat-keys .paoe-key {
  width:clamp(58px,9cqi,102px);
  height:clamp(40px,5.3cqi,56px);
  padding:0 0 5px;
}
.paos-cat-panel :deep(.cat-embedded :is(.chat-return-key,.chat-back-key)) {
  width:clamp(58px,8cqi,78px);
  height:clamp(40px,5.3cqi,54px);
  padding:0 0 5px;
}
.paoe-deck .paoe-cat-keys .paoe-key:hover,
.paos-cat-panel :deep(.cat-embedded :is(.header-actions button,.chat-return-key,.chat-back-key):hover:not(:disabled)) {filter:brightness(1.12)}
.paoe-deck .paoe-cat-keys .paoe-key:active,
.paos-cat-panel :deep(.cat-embedded :is(.header-actions button,.chat-return-key,.chat-back-key):active) {filter:brightness(.88);transform:translateY(1px)}
.paoe-cat-keys .icon,
.paos-cat-panel :deep(:is(.chat-return-key,.chat-back-key) .icon) {width:21px;height:21px}
.paoe-cat-stations {display:grid;gap:12px;align-content:stretch;min-width:0}
.paoe-cat-plan-sheet,
.paoe-cat-index-sheet {
  display:flex;flex-direction:column;gap:14px;
  padding:18px 22px;border-radius:10px;
  background:linear-gradient(160deg,#fbf9f4,#f4efe6);
  min-height:360px;
}
.paoe-sheet-head {
  display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding-bottom:10px;border-bottom:1px solid #dcd3c5;
}
.paoe-sheet-head h2 {font-size:1.15rem;margin:0}
.paoe-sheet-head small {color:#6b6055;font-size:12px}
.paoe-sheet-section h3,
.paoe-board-pending-plan h3 {margin:0 0 6px;font-size:.95rem;color:#3d342c}
.paoe-sheet-section p {margin:0;line-height:1.65;color:#4a4037}
.paoe-sheet-roster {margin:0;padding:0;list-style:none;display:grid;gap:8px}
.paoe-sheet-roster li {display:flex;flex-wrap:wrap;gap:6px 12px;padding:7px 10px;border:1px solid #e0d7ca;border-radius:6px;background:#faf7f1;font-size:13px}
.paoe-sheet-roster li span {color:#5f544a}
.paoe-board-team-panel {margin:0 !important;border-color:#d4cabe !important}
.paoe-board-pending-plan {display:grid;gap:10px;padding:12px 14px;border:1px solid #d4cabe;border-radius:8px;background:#fff}
.paoe-plan-review pre {margin:0;max-height:180px;overflow:auto;padding:8px 10px;border-radius:6px;background:#f7f3ec;font:inherit;font-size:12px;white-space:pre-wrap}
.paoe-inline-action {justify-self:start;padding:8px 14px;font-size:13px;font-weight:600;border-radius:4px}
.paoe-sheet-error {color:#a33636;margin:0}
.paoe-cat-tray {
  min-width:0;
  display:grid;
  grid-template-columns:repeat(3,minmax(0,1fr));
  grid-template-rows:repeat(2,minmax(196px,1fr));
  gap:12px;
  padding:clamp(12px,1.5cqi,19px);
  border:1px solid #704b53;
  border-radius:12px;
  background:linear-gradient(#603842,#472631 58%,#40242d);
  box-shadow:inset 0 2px #edc9c13d,inset 0 5px 14px #2920275e,0 1px #faf1e6;
}
.paoe-cat-seat, .paoe-cat-seat-empty {min-width:0;border-radius:8px}
.paoe-cat-seat {
  display:flex;flex-direction:column;align-items:stretch;
  padding:10px 13px 13px;
  color:#332c26;
  border:1px solid #bdb0a0;
  background:linear-gradient(155deg,#fdfaf4,#f3eee7 62%,#e7dfd5);
  box-shadow:inset 0 1px #fff,inset 0 -3px #bcb0a139,0 3px 6px #26141b80;
}
.paoe-cat-seat-empty {
  border:1px solid #714952;
  background:linear-gradient(170deg,#3d252d,#4b2a35);
  box-shadow:inset 0 2px 4px #28131c95,0 1px #ad757845;
}
.paoe-seat-state {align-self:flex-end;font-size:11px;color:#655747}
.paoe-seat-screen {
  align-self:center;
  display:grid;
  place-items:center;
  width:88px;
  height:88px;
  margin:4px 0 12px;
  padding:0;
  color:#b9e9ef;
  background:var(--paoe-vfd-dots),linear-gradient(#172429,#0b151a);
  border:1px solid #746b61;
  border-radius:6px;
  box-shadow:inset 0 2px 5px #020609dd,inset 0 1px #beeaf728,0 1px 1px #19171044;
  font:700 15px var(--font-monospace,monospace);
}
.paoe-seat-avatar-btn {cursor:pointer;transition:transform .12s,box-shadow .12s,border-color .12s}
.paoe-seat-avatar-btn:hover {border-color:#93d6df;box-shadow:inset 0 2px 5px #020609dd,0 0 0 2px #59d8ff44;transform:translateY(-1px)}
.paoe-seat-avatar-btn:active {transform:translateY(0)}
.paoe-seat-screen img {width:72px;height:auto;max-height:74px;object-fit:contain}
.paoe-seat-offline .paoe-seat-screen {filter:grayscale(1)}
.paoe-seat-offline .paoe-seat-screen > * {opacity:.5}
.paoe-seat-copy {padding-top:8px;border-top:1px solid #e1d8cc;box-shadow:0 -1px #fff9ef;overflow-wrap:anywhere;font-size:13px}
.paoe-seat-copy p {margin:.34em 0;line-height:1.35;color:#61564c}
.paoe-seat-copy > * {display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.paos-cat-panel :deep(.cat-workspace) {--surface:#f8f6f1;--paper:#e9e4dc;--ink:#302923;--line:#cec4b7;--accent:#5e544b;--accent-content:#fff9ef;--jade:#516d55}
.paos-cat-panel :deep(.cat-embedded) {
  display:grid;
  grid-template-columns:clamp(188px,22cqi,248px) minmax(0,1fr);
  gap:10px;
  background:transparent;
}
.paos-cat-panel :deep(.cat-embedded .rooms-panel) {
  min-width:0;
  padding:0 10px;
  border:1px solid var(--line);
  border-radius:6px;
  background:linear-gradient(#f0ece5,#e4ded3);
  box-shadow:inset 0 1px 2px #76685930,0 1px #fffaf3;
}
.paoe-deck.paos-cat-panel :deep(.paoe-cat-chat-display) {
  display:flex;
  justify-content:space-between;
  align-items:center;
  gap:6px;
  margin:-2px -11px 10px;
  padding-inline:24px;
}
.paos-cat-panel :deep(.paoe-cat-chat-display > div) {min-width:0}
.paoe-deck.paos-cat-panel :deep(.paoe-cat-chat-display h1) {
  margin-top:3px;
  font-size:clamp(14px,1.65cqi,18px);
  display:-webkit-box;
  -webkit-box-orient:vertical;
  -webkit-line-clamp:2;
  overflow:hidden;
  overflow-wrap:anywhere;
  mask:none;
}
.paos-cat-panel :deep(.cat-embedded .room-list-heading) {padding:0;gap:6px}
.paos-cat-panel :deep(.room-list-actions) {display:flex;gap:6px}
.paos-cat-panel :deep(.cat-embedded .room-tabs) {
  gap:1px;background:#e8e1d7;border:1px solid var(--line);border-radius:5px;box-shadow:inset 0 1px #cfc4b7;
}
.paos-cat-panel :deep(.cat-embedded .room-tabs button) {padding-inline:4px;border-radius:3px;white-space:nowrap}
.paos-cat-panel :deep(.cat-embedded .room-tabs button.selected) {color:#2f2822}
.paos-cat-panel :deep(.cat-embedded .room-list) {padding-bottom:14px}
.paos-cat-panel :deep(.cat-embedded .room-item) {
  position:relative;padding:9px 10px;margin-bottom:7px;border:1px solid #cfc6b8;border-radius:5px;background:#f8f5ee;
}
.paos-cat-panel :deep(.cat-embedded .room-item.selected::before) {
  content:"";position:absolute;inset:7px auto 7px 0;width:3px;border-radius:2px;background:#744753;
}
.paos-cat-panel :deep(.cat-embedded .room-item-icon) {display:none}
.paos-cat-panel :deep(.cat-embedded .room-item small) {margin-top:3px;opacity:.72}
.paos-cat-panel :deep(.cat-embedded .room-scope-select select) {
  padding:3px 6px;border:1px solid var(--line);border-radius:4px;background:#f8f5ee;color:var(--ink);font-size:12px;
}
.paos-cat-panel :deep(.cat-embedded .sidebar-footer) {
  display:flex;
  gap:4px;
  align-self:flex-start;
  position:relative;
  z-index:1;
  margin:0 -4px -5px;
  padding:3px 3px 0;
  transform:translateY(14px);
  border:1px solid #70675b;
  border-radius:2px;
  background:#25221f;
  box-shadow:inset 0 1px 2px #090807;
}
.paos-cat-panel :deep(.cat-embedded .conversation) {
  background:transparent;
}
.paos-cat-panel :deep(.cat-embedded .conversation-header) {
  padding:0 10px 0 16px;gap:8px;border:1px solid #bcb2a5;border-bottom-color:var(--line);
  border-radius:5px 5px 0 0;background:var(--surface);box-shadow:inset 0 2px 2px #65544325;
}
.paos-cat-panel :deep(.cat-embedded .room-heading h1) {display:none}
.paos-cat-panel :deep(.cat-embedded .room-subtitle) {margin:0;gap:6px 10px;flex-wrap:nowrap;white-space:nowrap}
.paos-cat-panel :deep(.cat-embedded .owner-chip) {
  display:block;min-width:0;overflow:hidden;text-overflow:ellipsis;
  padding:0;border:0;border-radius:0;color:inherit;background:none;
}
.paos-cat-panel :deep(.cat-embedded .room-subtitle > :not(:first-child)::before) {content:"·";margin-right:7px}
.paos-cat-panel :deep(.cat-embedded .connection i) {display:none}
.paos-cat-panel :deep(.cat-embedded .header-actions) {
  gap:1px;
  padding:2px 2px 0;
  background:#262422;
  border-radius:2px;
}
.paos-cat-panel :deep(.cat-embedded .header-actions button) {
  width:clamp(34px,4.2cqi,46px);
  height:33px;
  min-height:0;
  padding:0 0 3px;
}
.paos-cat-panel :deep(.cat-embedded .header-actions .icon) {width:17px;height:17px;opacity:1}
.paos-cat-panel :deep(.cat-embedded .header-actions button[aria-expanded=true]),
.paos-cat-panel :deep(.cat-embedded:has(.side-modal[open]) .members-button) {filter:brightness(.78)}
.paos-cat-panel :deep(.cat-embedded .timeline-area) {
  border:1px solid #c5bcaf;border-top:0;border-radius:0 0 3px 3px;
  background:var(--surface);box-shadow:inset 0 -2px #e0d9cd,0 2px 2px #51423530;
}
.paos-cat-panel :deep(.cat-embedded .messages) {padding:14px 16px 21px;scrollbar-gutter:auto}
.paos-cat-panel :deep(.cat-embedded .message-column) {max-width:none}
.paos-cat-panel :deep(.cat-embedded .day-divider) {margin:2px 0 15px}
.paos-cat-panel :deep(.cat-embedded .day-divider span) {padding:0 4px;border:0;background:none}
.paos-cat-panel :deep(.cat-embedded .message) {grid-template-columns:44px minmax(0,1fr);gap:12px;margin-bottom:18px}
.paos-cat-panel :deep(.cat-embedded .message .avatar) {width:44px;height:44px;border-radius:6px;font-size:14px}
.paos-cat-panel :deep(.cat-embedded .tone-human) {background:#e6dfd4;color:#302923;border:1px solid #cfc6b8}
.paos-cat-panel :deep(.cat-embedded .vfd-avatar) {background:#10191e;border:1px solid #625e55;box-shadow:inset 0 2px 4px #020609}
.paos-cat-panel :deep(.cat-embedded .vfd-avatar img) {width:34px;height:auto;max-height:36px;object-fit:contain}
.paos-cat-panel :deep(.cat-embedded .composer) {
  margin-top:12px;padding:11px 15px 8px;border:1px solid #cec4b7;border-radius:7px;background:#f2eee7;
  box-shadow:inset 0 1px #fff,0 1px 2px #51423521;
}
.paos-cat-panel :deep(.cat-embedded .composer-inner) {max-width:none}
.paos-cat-panel :deep(.cat-embedded .composer form) {padding:0;border:0;background:none;box-shadow:none}
.paos-cat-panel :deep(.cat-embedded .composer textarea) {
  min-height:54px;padding:12px;border:1px solid #c8beaf;border-radius:6px;background:var(--surface);
  font-size:13px;box-shadow:inset 0 1px 2px #51423517;
}
.paos-cat-panel :deep(.cat-embedded .composer textarea:focus-visible) {outline:2px solid #5e544b;outline-offset:1px}
.paos-cat-panel :deep(.cat-embedded .composer-footer) {margin-top:8px}
.paos-cat-panel :deep(.cat-embedded .human-dot) {display:none}
.paos-cat-panel :deep(.cat-embedded :is(.room-list-actions button,.reply-action,.latest-button,.mention-toggle)) {
  width:30px;height:30px;min-height:30px;padding:0;
  border:1px solid #aba092;border-radius:3px;
  background:linear-gradient(#e5ded3,#d5cbbe);
  color:#2f2923;
  box-shadow:inset 0 1px #f8f3eb,0 1px 1px #2f261e26;
}
.paos-cat-panel :deep(.cat-embedded :is(.room-list-actions button,.reply-action,.latest-button,.mention-toggle):hover:not(:disabled)) {
  background:linear-gradient(#ece6dc,#ddd4c7);border-color:#9b9082;
}
.paos-cat-panel :deep(.cat-embedded .send-button) {
  width:34px;height:30px;min-height:30px;padding:0;
  border:1px solid #5a544e;border-radius:3px;
  background:linear-gradient(#464440,#2c2a27);
  color:#f3ede2;
  box-shadow:inset 0 1px #eee0c527,0 1px 2px #14121066;
}
.paos-cat-panel :deep(.cat-embedded .send-button:disabled) {
  border-color:#d5cdc1;
  background:#e8e2d8;
  color:#9c9388;
  box-shadow:none;
  opacity:1;
}
.paos-cat-panel :deep(.cat-embedded .send-button:hover:not(:disabled)) {filter:brightness(1.12)}
.paos-cat-panel :deep(.cat-embedded :is(.room-list-actions button,.reply-action,.latest-button,.mention-toggle,.send-button) .icon) {width:15px;height:15px}
.paos-cat-panel :deep(.cat-embedded .latest-button) {width:auto;min-width:30px;padding-inline:9px;border-radius:4px}
.paos-cat-panel :deep(.cat-embedded .reply-action span) {display:none}
.paos-cat-panel :deep(.cat-embedded .side-modal) {
  position:absolute;
  inset:47px 10px auto auto;
  width:min(300px,calc(100% - 20px));
  height:auto;
  max-height:calc(100% - 160px);
  margin:0;
  padding:0;
  overflow:auto;
  z-index:10;
}
.paos-cat-panel :deep(.cat-embedded .side-modal[open]) {display:block;pointer-events:auto}
.paos-cat-panel :deep(.cat-embedded .member-sheet) {
  width:100%;
  height:auto;
  max-height:inherit;
  margin:0;
  padding:12px;
  border-radius:6px;
}
.paos-cat-panel :deep(.cat-embedded .member-row) {gap:8px;padding:8px 0}
.paos-cat-panel :deep(.cat-embedded .member-row .avatar) {width:34px;height:34px;border-radius:5px}
.paos-cat-panel :deep(.cat-embedded .member-sheet .dialog-heading) {margin-bottom:8px}

@container (max-width:620px) {
  .paos-cat-panel :deep(.cat-embedded) {display:block}
  .paos-cat-panel :deep(.cat-embedded .conversation) {height:100%}
  .paos-cat-panel :deep(.cat-embedded .room-heading h1) {display:block;font-size:1rem}
  .paos-cat-panel :deep(.cat-embedded .rooms-panel) {
    display:none;
    position:absolute;
    inset:0 auto 0 0;
    width:min(255px,85%);
    z-index:9;
  }
  .paos-cat-panel :deep(.cat-embedded .rooms-panel.open) {display:flex}
  .paos-cat-panel :deep(.cat-embedded .sidebar-scrim) {
    display:block;
    position:absolute;
    inset:0;
    border:0;
    background:#11182745;
    z-index:8;
  }
  .paos-cat-panel :deep(.cat-embedded :is(.mobile-menu,.sidebar-close)) {display:inline-flex}
}
@container (min-width:621px) {
  .paos-cat-panel :deep(.cat-embedded .rooms-panel) {
    display:flex;
    position:static;
    width:auto;
    box-shadow:none;
  }
  .paos-cat-panel :deep(.cat-embedded :is(.mobile-menu,.sidebar-close,.sidebar-scrim)) {display:none}
}
@container (max-width:830px) {
  .paoe-cat-grid {grid-template-columns:clamp(158px,22cqi,194px) minmax(0,1fr)}
  .paoe-cat-tray {grid-template-columns:repeat(2,minmax(0,1fr));grid-template-rows:none;grid-auto-rows:minmax(186px,1fr)}
}
@container (max-width:560px) {
  .paoe-cat-grid {grid-template-columns:minmax(0,1fr)}
  .paoe-cat-tools {display:contents}
  .paoe-cat-keys {order:1}
}
</style>