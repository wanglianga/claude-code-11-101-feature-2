<template>
  <div v-if="st">
    <!-- 标题与演示控制 -->
    <div class="card">
      <div class="card-title">
        <div>
          <h3>🔀 借用车道方向切换办理（A/B 可隔离车道段）</h3>
          <span class="sub">
            入口实际关闭 → 各段核实为空 → 隔离边界落实 → 方向标志切换(1 分钟确认) → 重新开放；
            改许可方向字段 ≠ 现场已完成。道路/车辆/设备均为<b>虚构模拟</b>。
          </span>
        </div>
        <div class="row">
          <span class="tag blue dot">模拟时钟 第 {{ o.clock_min }} 分钟</span>
          <span class="tag">阶段 #{{ o.phase }}</span>
          <span class="tag">版本 v{{ o.version }}</span>
          <button class="btn sm amber" @click="resetDemo" v-if="canOperate">↺ 重置方向场景</button>
        </div>
      </div>

      <div class="row" style="gap:14px">
        <span class="tag purple">{{ o.code }}</span>
        <span class="tag" :class="statusColor(o.status)">{{ o.status_label }}</span>
        <span class="muted small">关联许可 {{ o.permit_code }}（仅引用，方向互锁独立办理）</span>
        <span class="spacer"></span>
        <span class="muted small" v-if="o.strategy">
          方案：<b>{{ o.strategy === 'whole' ? '整条统一切换' : '分段切换' }}</b>
        </span>
      </div>

      <!-- 请求方向 vs 现场已确认方向 -->
      <div class="dir-grid">
        <div class="dir-card req">
          <div class="muted small">请求方向（办理单）</div>
          <div class="dir-arrow">{{ arrow(o.requested_direction) }}</div>
          <div class="dir-label">{{ o.requested_direction_short }}</div>
          <div class="dir-full muted small">{{ o.requested_direction_label }}</div>
          <div class="row" style="justify-content:center;margin-top:6px" v-if="canOperate && live">
            <button class="btn sm" :class="o.requested_direction==='east'?'primary':''"
                    @click="reqDir('east')">令东向 A→B</button>
            <button class="btn sm" :class="o.requested_direction==='west'?'amber':''"
                    @click="reqDir('west')">令西向 B→A</button>
          </div>
        </div>
        <div class="dir-card" v-for="s in st.segments" :key="'d'+s.code"
             :class="s.field_direction===o.requested_direction ? 'ok' : 'wait'">
          <div class="muted small">{{ s.code }} 段 · 现场已确认方向</div>
          <div class="dir-arrow">{{ arrow(s.field_direction) }}</div>
          <div class="dir-label">{{ s.field_direction_short }}</div>
          <div class="dir-full muted small">{{ s.field_direction_label }}</div>
          <div style="margin-top:6px">
            <span class="tag green" v-if="s.field_direction===o.requested_direction">与请求一致</span>
            <span class="tag amber" v-else>仍是原/另一方向</span>
            <span class="tag blue" v-if="s.sign_pending">标志切换确认中(第{{ s.sign_ready_at_min }}分)</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 下一条允许动作 + 阻塞 -->
    <div class="card" :class="{ 'next-danger': hasDanger }">
      <div class="card-title" style="margin-bottom:8px">
        <h3>🧭 下一条允许的控制动作</h3>
      </div>

      <div v-if="st.next_action" class="next-box" :class="st.next_action.tone">
        <div>
          <div style="font-weight:800;font-size:15px">{{ st.next_action.label }}</div>
          <div class="small muted" style="margin-top:3px">{{ st.next_action.desc }}</div>

          <!-- 选择方案 -->
          <div class="row" style="margin-top:10px" v-if="st.next_action.key==='choose_strategy' && canOperate">
            <button v-for="c in st.next_action.choices" :key="c.key"
                    class="btn primary" @click="choose(c.strategy)">{{ c.label }}</button>
          </div>

          <!-- 人工复核内联表单 -->
          <div class="row reconcile-inline"
               v-if="st.next_action.key && st.next_action.key.startsWith('reconcile_')">
            <input class="input" type="number" min="0" style="width:110px"
                   v-model.number="recForm[segOf(st.next_action.key)].count" />
            <input class="input" style="width:260px" placeholder="复核备注（可选）"
                   v-model="recForm[segOf(st.next_action.key)].note" />
            <button class="btn amber" v-if="canReview"
                    @click="reconcile(segOf(st.next_action.key))">提交人工清点结论</button>
          </div>
        </div>
        <button class="btn lg" :class="btnTone(st.next_action.tone)"
                v-if="showRun(st.next_action) && canOperate"
                @click="runNext">执行：{{ runLabel(st.next_action) }}</button>
      </div>

      <div v-if="st.blockers && st.blockers.length" class="blockers">
        <div v-for="(b,i) in st.blockers" :key="i" class="alert red" style="margin-bottom:8px">
          <b>⚠ {{ b.title }}</b>
          <div class="small">{{ b.detail }}</div>
          <div class="row" style="margin-top:7px">
            <button v-for="r in b.recoveries" :key="r.key" class="btn sm"
                    @click="runRecovery(r)">{{ r.label }}</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 现场示意 -->
    <div class="card">
      <div class="card-title"><h3>🛣 虚构现场示意（方向 / 占用 / 门 / 入口）</h3>
        <span class="sub">箭头为现场标志确认方向；红框=未知或故障，绿框=已核实为空/开放</span>
      </div>
      <div class="diagram-scroll">
        <div class="diagram">
          <div class="end-node" :class="deviceTone('ENT_A')">
            <div class="node-title">西端入口 ENT_A</div>
            <div class="node-state">{{ devLabel('ENT_A') }}</div>
            <button class="btn sm" style="margin-top:6px" v-if="canOperate && live"
                    @click="deviceAct('ENT_A', dev('ENT_A').confirmed_state==='closed'?'open':'close')">
              {{ dev('ENT_A').confirmed_state==='closed' ? '开放入口' : '关闭入口' }}
            </button>
          </div>

          <div class="seg-node" v-for="s in st.segments" :key="'n'+s.code"
               :class="segTone(s)">
            <div class="node-title">{{ s.code }} 段</div>
            <div class="big-arrow">{{ arrow(s.field_direction) }}</div>
            <div><span class="tag" :class="occColor(s.occupancy_state)">{{ s.occupancy_label }}</span></div>
            <div class="small mono" style="margin-top:4px" v-if="s.inside_count!==null">
              在段 <b>{{ s.inside_count }}</b> 辆 · 入{{ s.entry_count }}/出{{ s.exit_count }}
            </div>
            <div class="small" style="margin-top:2px" v-else>在段 <b>未知</b></div>
            <div class="branch-slot" v-if="s.code==='B'">
              <div class="branch-line"></div>
              <div class="branch-node" :class="deviceTone('BR_B')">
                <div class="small"><b>B 独立支路</b></div>
                <div class="small">{{ devLabel('BR_B') }}</div>
                <button class="btn sm" style="margin-top:4px" v-if="canOperate && live"
                        @click="deviceAct('BR_B', dev('BR_B').confirmed_state==='open'?'close':'open')">
                  {{ dev('BR_B').confirmed_state==='open' ? '关闭支路' : '开放支路' }}
                </button>
              </div>
            </div>
          </div>

          <div class="gate-node" :class="deviceTone('GATE_AB')">
            <div class="node-title">段间门</div>
            <div class="gate-icon">{{ dev('GATE_AB').confirmed_state==='closed' ? '🚧' : '➡' }}</div>
            <div class="node-state">{{ devLabel('GATE_AB') }}</div>
            <div class="row" style="justify-content:center;margin-top:6px" v-if="canOperate && live">
              <button class="btn sm" @click="deviceAct('GATE_AB','close')">关闭</button>
              <button class="btn sm success" @click="deviceAct('GATE_AB','open')">开启</button>
            </div>
          </div>

          <div class="end-node" :class="deviceTone('ENT_B')">
            <div class="node-title">东端入口 ENT_B</div>
            <div class="node-state">{{ devLabel('ENT_B') }}</div>
            <button class="btn sm" style="margin-top:6px" v-if="canOperate && live"
                    @click="deviceAct('ENT_B', dev('ENT_B').confirmed_state==='closed'?'open':'close')">
              {{ dev('ENT_B').confirmed_state==='closed' ? '开放入口' : '关闭入口' }}
            </button>
          </div>
        </div>
      </div>

      <!-- 时间算例里程碑 -->
      <div class="mile-row">
        <div class="mile" :class="{hit: o.branch_service_at_min===1}">
          <b>第 1 分钟</b><span>分段：开放 B 独立支路</span>
          <span class="tag green" v-if="o.branch_service_at_min!=null">实际第 {{ o.branch_service_at_min }} 分</span>
        </div>
        <div class="mile" :class="{hit: o.full_connected_at_min===6 || o.completed_at_min===6}">
          <b>第 6 分钟</b><span>整条恢复 / 分段全线联通</span>
          <span class="tag green" v-if="o.full_connected_at_min!=null">联通第 {{ o.full_connected_at_min }} 分</span>
          <span class="tag blue" v-if="o.completed_at_min!=null">完成第 {{ o.completed_at_min }} 分</span>
        </div>
      </div>
    </div>

    <div class="grid cols-2">
      <!-- 左：各段占用依据 + 清空/复核 -->
      <div>
        <div class="card" v-for="s in st.segments" :key="'seg'+s.code" :id="'seg-card-'+s.code">
          <div class="card-title">
            <h3>{{ s.code }} 段占用依据与清空确认</h3>
            <span class="tag" :class="occColor(s.occupancy_state)">{{ s.occupancy_label }}</span>
          </div>
          <div class="small muted">{{ s.name }} · {{ s.chainage_label }}</div>

          <div class="basis-grid">
            <div><span class="muted small">占用结论</span><br><b>{{ s.inside_count===null ? '未知（禁止判空）' : s.inside_count+' 辆' }}</b></div>
            <div><span class="muted small">台账结存</span><br><b class="mono">{{ s.ledger_balance }}</b></div>
            <div><span class="muted small">进入 / 驶离</span><br><b class="mono">{{ s.entry_count }} / {{ s.exit_count }}</b></div>
            <div><span class="muted small">最大序号</span><br><b class="mono">#{{ s.seq_max }}</b></div>
            <div><span class="muted small">事件链路</span><br>
              <span class="tag" :class="s.feed_state==='online'?'green':'red'">{{ s.feed_state==='online'?'在线':'断联' }}</span></div>
            <div><span class="muted small">完整性</span><br>
              <span class="tag" :class="s.integrity==='ok'?'green':'red'">{{ s.integrity_label }}</span></div>
          </div>

          <div class="alert blue small" v-if="s.basis==='manual' && s.manual_valid">
            🧑‍🔧 当前以<b>人工复核清点 {{ s.manual_base_count }} 辆</b>为基准
            （{{ s.manual_by_name || '复核员' }} · 第 {{ s.manual_at_min }} 分）：{{ s.manual_note }}
          </div>

          <div style="margin:8px 0">
            <span class="muted small">清空确认：</span>
            <span class="tag green" v-if="s.clear_status==='confirmed' && s.clear_valid">
              已确认（第 {{ s.clear_confirmed_at_min }} 分 · 阶段 #{{ s.clear_phase }} · {{ s.clear_confirmed_by_name }}）
            </span>
            <span class="tag red" v-else-if="s.clear_status==='overturned'">
              已被推翻（第 {{ s.overturned_at_min }} 分）：{{ s.overturn_reason }}
            </span>
            <span class="tag amber" v-else-if="s.clear_status==='confirmed'">旧阶段确认，须在当前阶段重做</span>
            <span class="tag" v-else>尚未确认</span>
          </div>
          <div class="small muted" v-if="s.clear_basis && s.clear_status==='confirmed'">{{ s.clear_basis }}</div>

          <div class="row" style="margin-top:10px" v-if="canOperate && live">
            <button class="btn primary sm" @click="confirmClear(s.code)">核实并确认 {{ s.code }} 已清空</button>
            <button class="btn amber sm" @click="drain(s.code,1)">模拟 1 辆原方向驶离</button>
          </div>

          <div class="reconcile-box" v-if="canReview && live">
            <div class="small" style="font-weight:700;margin-bottom:6px">人工复核清点（缺号/不平/断联的可执行恢复）</div>
            <div class="row">
              <input class="input sm-count" type="number" min="0" v-model.number="recForm[s.code].count" />
              <input class="input" style="flex:1;min-width:160px" v-model="recForm[s.code].note" placeholder="清点备注" />
              <button class="btn amber sm" @click="reconcile(s.code)">提交复核</button>
            </div>
          </div>
        </div>

        <!-- 边界设备与模拟行为 -->
        <div class="card">
          <div class="card-title"><h3>🚧 边界 / 标志设备与模拟行为</h3></div>
          <table class="tbl">
            <thead><tr><th>设备</th><th>实际/确认状态</th><th>模拟模式</th><th>回执</th><th></th></tr></thead>
            <tbody>
              <tr v-for="d in st.devices" :key="d.code">
                <td><b>{{ d.name }}</b><div class="small muted mono">{{ d.code }}</div></td>
                <td>
                  <span class="tag" :class="deviceTagColor(d)">{{ deviceText(d) }}</span>
                  <span class="tag amber" v-if="d.pending">指令待回执</span>
                </td>
                <td>
                  <select class="input sm-input" :value="d.sim_mode"
                          @change="setSimMode(d.code,$event.target.value)" :disabled="!canOperate">
                    <option value="auto_success">自动成功</option>
                    <option value="auto_reject">自动拒绝/失败</option>
                    <option value="manual">人工回执</option>
                  </select>
                </td>
                <td class="small" :style="{color:d.last_result==='rejected'?'var(--red)':'var(--green)'}">
                  {{ d.last_result === 'rejected' ? '上次被拒绝' : (d.last_result==='confirmed'?'上次成功':'—') }}
                </td>
                <td>
                  <button class="btn sm" v-if="d.kind!=='sign' && canReview && live"
                          @click="manualBoundary(d.code)">人工确认状态</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- 右：办理操作 + 模拟器 + 日志 -->
      <div>
        <div class="card">
          <div class="card-title"><h3>🎛 办理控制</h3></div>
          <div class="row" style="margin-bottom:10px" v-if="canOperate && live">
            <button class="btn primary" @click="closeEntrances">一键入口禁行（两端关闭）</button>
            <button class="btn success" @click="reopen">按新方向重新开放两端入口</button>
          </div>
          <div class="row" style="margin-bottom:10px" v-if="canOperate && live">
            <button class="btn primary" @click="switchWhole" :disabled="o.strategy!=='whole'">整条 A+B 切换标志</button>
            <button class="btn primary sm" @click="switchSign('A')">切 A 标志</button>
            <button class="btn primary sm" @click="switchSign('B')">切 B 标志</button>
            <button class="btn" @click="recheck" v-if="canReview">🔍 联通前核对方向</button>
          </div>
          <div class="row" style="margin-bottom:10px" v-if="canOperate && live">
            <button class="btn amber" @click="advance(1)">⏩ 推进模拟时钟 1 分钟</button>
            <button class="btn" @click="advance(5)">推进 5 分钟</button>
          </div>

          <div class="alert amber small" v-if="o.status==='canceled_hold'">
            <b>办理已取消，现场保持：</b>{{ o.cancel_reason }}（第 {{ o.canceled_at_min }} 分）。
            方向/门状态未回滚、历史未删除。
          </div>
          <div class="row" v-if="canOperate && o.status==='canceled_hold'">
            <button class="btn amber" @click="rollback">↩ 发起安全回切（重走互锁）</button>
            <button class="btn danger" @click="manualClose" v-if="canReview">🧑‍⚖️ 人工复核后终结</button>
          </div>
          <div class="row" style="margin-top:12px" v-if="canOperate && live">
            <button class="btn danger sm" @click="cancelOrder">🛑 操作员取消本办理</button>
          </div>
          <div class="alert green small" v-if="o.status==='completed'">
            🏁 已于第 {{ o.completed_at_min }} 分钟完成；历史通行与全部回执保留可查。
          </div>
          <div class="alert blue small" v-if="o.status==='closed_manual'">
            🧑‍⚖️ 已人工复核终结（第 {{ o.manual_closed_at_min }} 分）：{{ o.manual_note }}
          </div>
        </div>

        <!-- 异常模拟器 -->
        <div class="card" style="border-color:#fca5a5" v-if="canOperate">
          <div class="card-title"><h3 style="color:var(--red)">🧪 车辆事件 / 异常模拟器</h3></div>
          <div class="row" style="margin-bottom:8px">
            <select class="input sm-input" v-model="anomSeg">
              <option value="A">A 段</option><option value="B">B 段</option>
            </select>
            <button class="btn sm danger" @click="feed(anomSeg,'offline')">注入断联</button>
            <button class="btn sm success" @click="feed(anomSeg,'online')">恢复连接</button>
            <button class="btn sm amber" @click="flag(anomSeg,true)">注入计数不平</button>
            <button class="btn sm" @click="flag(anomSeg,false)">消除不平</button>
          </div>
          <div class="row" style="margin-bottom:10px">
            <button class="btn sm danger" @click="injectGap(anomSeg)">注入缺号事件(跳过下一序号)</button>
            <button class="btn sm" @click="drain(anomSeg,1)">继续清空 1 辆</button>
            <button class="btn sm" @click="forceGateOpen">模拟段间门实际被打开</button>
          </div>

          <div class="custom-event">
            <div class="small" style="font-weight:700;margin-bottom:6px">任意车辆事件（可指定序号 / 注入旧阶段晚到事件）</div>
            <div class="row">
              <select class="input xs" v-model="evForm.segment"><option>A</option><option>B</option></select>
              <select class="input xs" v-model="evForm.kind"><option value="entry">entry 入</option><option value="exit">exit 出</option></select>
              <input class="input xs" type="number" placeholder="序号seq" v-model="evForm.seq" />
              <input class="input xs" type="number" placeholder="旧phase" v-model="evForm.phase" />
              <input class="input" style="width:130px" placeholder="车牌(可选)" v-model="evForm.vehicle_ref" />
              <button class="btn primary sm" @click="sendEvent">注入事件</button>
            </div>
            <div class="small muted" style="margin-top:5px">
              phase 填一个小于当前 #{{ o.phase }} 的阶段号 → 该事件只更新对应旧阶段，标记 stale_phase，不越过当前互锁。
            </div>
          </div>
        </div>

        <!-- 指令/回执 -->
        <div class="card">
          <div class="card-title"><h3>📨 指令与回执（阶段隔离）</h3></div>
          <div style="max-height:260px;overflow:auto">
            <div v-for="c in st.commands.slice(0,14)" :key="c.id" class="cmd-line">
              <div class="row">
                <span class="tag" :class="c.is_stale_phase?'red':'blue'">P{{ c.phase }}{{ c.is_stale_phase?' 旧':'' }}</span>
                <b class="mono small">{{ c.device_code }}</b>
                <span class="small">{{ actionLabel(c.action) }}<template v-if="c.payload"> → {{ dirShort(c.payload) }}</template></span>
                <span class="spacer"></span>
                <span class="tag amber" v-if="c.status==='pending'">待回执</span>
                <span class="tag green" v-else-if="c.result==='confirmed'">成功</span>
                <span class="tag red" v-else>拒绝</span>
                <template v-if="c.status==='pending' && canOperate">
                  <button class="btn sm success" @click="respond(c.id,'confirmed')">回成功</button>
                  <button class="btn sm danger" @click="respond(c.id,'rejected')">回失败</button>
                </template>
              </div>
            </div>
          </div>
          <div class="small" style="font-weight:700;margin:10px 0 4px">最近回执</div>
          <div style="max-height:200px;overflow:auto">
            <div v-for="r in st.receipts.slice(0,12)" :key="r.id" class="cmd-line">
              <div class="row">
                <span class="tag" :class="rcptColor(r.disposition)">{{ rcptLabel(r.disposition) }}</span>
                <span class="tag" :class="r.result==='confirmed'?'green':'red'">{{ r.result==='confirmed'?'成功':'拒绝' }}</span>
                <span class="small">P{{ r.phase }} · {{ r.device_code }} · {{ actionLabel(r.action) }}</span>
              </div>
              <div class="small muted" v-if="r.note">{{ r.note }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 车辆台账 + 审计日志 -->
    <div class="grid cols-2">
      <div class="card">
        <div class="card-title"><h3>🚗 各段车辆事件台账（追加写，不可抹除）</h3></div>
        <table class="tbl">
          <thead><tr><th>分</th><th>段</th><th>序号</th><th>类型</th><th>车牌</th><th>阶段</th><th>处置</th></tr></thead>
          <tbody>
            <tr v-for="e in st.events.slice(0,30)" :key="e.id" :class="{'stale-row':e.disposition==='stale_phase'}">
              <td class="mono">{{ e.at_min }}</td>
              <td><b>{{ e.segment }}</b></td>
              <td class="mono">{{ e.seq ?? '—' }}</td>
              <td><span class="tag" :class="e.kind==='entry'?'blue':'green'">{{ e.kind==='entry'?'进入':'驶离' }}</span></td>
              <td class="small mono">{{ e.vehicle_ref }}</td>
              <td>P{{ e.phase }}</td>
              <td><span class="tag" :class="e.disposition==='applied'?'green':'red'">
                {{ e.disposition==='applied'?'applied':'stale_phase' }}</span></td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="card">
        <div class="card-title"><h3>📜 办理 / 互锁日志（现场为何如此状态）</h3>
          <button class="btn sm" @click="refreshDs(false)">刷新</button>
        </div>
        <div style="max-height:460px;overflow:auto">
          <div v-for="l in st.logs" :key="l.id" class="log-line" :class="l.level">
            <span class="log-min mono">第{{ l.at_min }}分</span>
            <span class="log-actor muted small">{{ l.actor }}</span>
            <div class="log-msg">{{ l.message }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <div v-else class="card">
    <h3>🔀 方向切换办理</h3>
    <p class="muted">正在加载 A/B 段互锁态势…若长时间为空，请确认后端 <code>/api/direction-switch/state</code> 可用。</p>
    <div style="height:120px"></div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import api, { errText } from '../api.js'
import { session, dsStore, refreshDs, startDsPolling, stopDsPolling } from '../store.js'
import { toast } from '../toast.js'

const st = computed(() => dsStore.state)
const o = computed(() => st.value?.order || {})
const canOperate = computed(() => ['field', 'dispatcher'].includes(session.user?.role))
const canReview = computed(() => ['field', 'dispatcher', 'reviewer'].includes(session.user?.role))
const live = computed(() => ['draft', 'active', 'rolling_back'].includes(o.value.status))
const hasDanger = computed(() => (st.value?.blockers || []).some((b) => b.severity === 'danger'))

const anomSeg = ref('A')
const recForm = reactive({ A: { count: 0, note: '' }, B: { count: 0, note: '' } })
const evForm = reactive({ segment: 'A', kind: 'entry', seq: '', phase: '', vehicle_ref: '' })

onMounted(startDsPolling)
onUnmounted(stopDsPolling)

function arrow(d) { return d === 'east' ? '➡️' : '⬅️' }
function segOf(key) { return key.slice(-1) }
function dirShort(p) { return p === 'east' ? '东向' : p === 'west' ? '西向' : p }
function actionLabel(a) {
  return { close: '关闭', open: '开启', switch_sign: '切换标志', manual_confirm: '人工确认' }[a] || a
}
function dev(code) { return st.value.devices.find((d) => d.code === code) }
function devLabel(code) {
  const d = dev(code)
  if (!d) return ''
  if (d.kind === 'sign') return dirShort(d.confirmed_state)
  return { open: '已开启', closed: '已关闭', opening: '开启中…', closing: '关闭中…', fault: '故障/失败' }[d.confirmed_state]
    + (d.state === 'fault' ? '（上次失败）' : '')
}
function deviceTone(code) {
  const d = dev(code)
  if (!d) return ''
  if (d.state === 'fault' || d.last_result === 'rejected') return 'tone-red'
  if (d.confirmed_state === 'closed') return 'tone-blue'
  if (d.confirmed_state === 'open') return 'tone-green'
  return 'tone-amber'
}
function deviceTagColor(d) {
  if (d.kind === 'sign') return d.confirmed_state ? 'purple' : ''
  if (d.state === 'fault' || d.last_result === 'rejected') return 'red'
  return d.confirmed_state === 'closed' ? 'blue' : 'green'
}
function deviceText(d) {
  if (d.kind === 'sign') return dirShort(d.confirmed_state) + (d.pending ? ' / 切换中' : '')
  return { open: '开启', closed: '关闭', fault: '故障' }[d.confirmed_state] || d.confirmed_state
}
function segTone(s) {
  if (s.occupancy_state === 'unknown') return 'tone-red'
  if (s.clear_valid) return 'tone-green'
  if (s.occupancy_state === 'empty_detected') return 'tone-blue'
  return 'tone-amber'
}
function occColor(x) { return { occupied: 'amber', empty_detected: 'green', unknown: 'red' }[x] || '' }
function statusColor(x) {
  return { completed: 'green', active: 'blue', rolling_back: 'amber', canceled_hold: 'red',
    closed_manual: 'purple', draft: '' }[x] || ''
}
function rcptColor(d) { return { applied: 'green', duplicate: 'amber', stale_phase: 'red' }[d] || '' }
function rcptLabel(d) { return { applied: 'applied 已应用', duplicate: 'duplicate 重复', stale_phase: 'stale_phase 旧阶段' }[d] || d }
function btnTone(t) {
  return { primary: 'primary', success: 'success', danger: 'danger', amber: 'amber' }[t] || 'primary'
}
function showRun(n) {
  return n.key !== 'choose_strategy' && n.key !== 'done' && n.key !== 'done_manual'
    && !(n.key && n.key.startsWith('reconcile_'))
}
function runLabel(n) {
  if (n.key === 'advance_clock') return '推进 1 分钟'
  return '执行'
}

async function call(fn, okMsg) {
  try {
    const r = await fn()
    if (r.data && r.data.state) dsStore.state = r.data.state
    if (okMsg) toast(okMsg, 'success')
    return r.data
  } catch (e) {
    toast(errText(e), 'error', 8000)
    refreshDs()
    return null
  }
}
const ver = () => ({ expected_version: o.value.version })

function resetDemo() {
  if (!confirm('确定重置方向切换场景到题面初始状态？（A 两车 / B 已空 / 门已关闭）')) return
  call(() => api.post('/api/direction-switch/sim/reset', { gate_state: 'closed' }), '方向场景已重置')
}
function choose(strategy) {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/strategy`,
    { strategy, ...ver() }), strategy === 'whole' ? '已选择整条方案' : '已选择分段方案')
}
function reqDir(t) {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/request-direction`,
    { target_direction: t, ...ver() }), '方向命令已受理')
}
function closeEntrances() {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/close-entrances`, ver()))
}
function reopen() {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/reopen-entrances`, ver()),
    '已按新方向重新开放')
}
function switchWhole() {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/switch-whole-sign`, ver()))
}
function switchSign(seg) {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/segments/${seg}/switch-sign`, ver()))
}
function confirmClear(seg) {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/segments/${seg}/confirm-clear`,
    { note: '值守员现场核实为空', ...ver() }), `${seg} 段清空已确认`)
}
function reconcile(seg) {
  const f = recForm[seg]
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/segments/${seg}/reconcile`,
    { actual_count: Number(f.count) || 0, note: f.note || '现场人工清点复核', ...ver() }),
    `${seg} 段人工复核结论已提交`)
}
function recheck() {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/recheck`, ver()), '两边方向核对一致')
}
function rollback() {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/rollback`, ver()), '已进入安全回切办理')
}
function cancelOrder() {
  const reason = prompt('取消原因：', '操作员取消') || '操作员取消'
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/cancel`,
    { reason, ...ver() }), '办理已取消，现场保持')
}
function manualClose() {
  const note = prompt('人工复核 / 终结备注：', '转人工导流处置') || '人工复核终结'
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/manual-close`,
    { note, ...ver() }), '已人工复核终结')
}
function deviceAct(code, action) {
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/devices/${code}/act`,
    { action, ...ver() }))
}
function manualBoundary(code) {
  const state = confirm(`将 ${code} 人工确认为“确定”=关闭，“取消”=开启。`) ? 'closed' : 'open'
  const note = prompt('人工复核备注：', '现场目检确认') || '现场人工确认'
  return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/devices/${code}/manual-confirm`,
    { state, note, ...ver() }), '人工确认已生效')
}
function setSimMode(code, mode) {
  call(() => api.put(`/api/direction-switch/orders/${o.value.id}/devices/${code}/sim-config`,
    { sim_mode: mode }), '模拟模式已更新')
}
function advance(min) {
  return call(() => api.post('/api/direction-switch/sim/advance', { minutes: min }))
}
function drain(seg, count = 1) {
  return call(() => api.post('/api/direction-switch/sim/drain', { segment: seg, count }))
}
function feed(seg, stateName) {
  return call(() => api.post('/api/direction-switch/sim/feed', { segment: seg, state: stateName }))
}
function flag(seg, imbalance) {
  return call(() => api.post('/api/direction-switch/sim/count-flag', { segment: seg, imbalance }))
}
function injectGap(seg) {
  const s = st.value.segments.find((x) => x.code === seg)
  const skipSeq = (s.seq_max || 0) + 2 // 跳过“下一个应有序号”制造缺号
  return call(() => api.post('/api/direction-switch/sim/vehicle-event',
    { segment: seg, kind: 'exit', seq: skipSeq, note: '模拟器故意制造缺号' }), `已注入缺号事件 #${skipSeq}`)
}
function forceGateOpen() {
  return call(() => api.post('/api/direction-switch/sim/device-state',
    { device_code: 'GATE_AB', state: 'open' }), '已模拟段间门实际被打开')
}
function sendEvent() {
  const body = { segment: evForm.segment, kind: evForm.kind }
  if (evForm.seq !== '' && evForm.seq !== null) body.seq = Number(evForm.seq)
  if (evForm.phase !== '' && evForm.phase !== null) body.phase = Number(evForm.phase)
  if (evForm.vehicle_ref) body.vehicle_ref = evForm.vehicle_ref
  return call(() => api.post('/api/direction-switch/sim/vehicle-event', body), '事件已注入')
}
function respond(cid, result) {
  return call(() => api.post(`/api/direction-switch/commands/${cid}/respond`,
    { result, note: '界面人工触发回执' }), `回执已处理：${result}`)
}

function runNext() {
  const n = st.value.next_action
  if (!n) return
  const k = n.key
  if (n.params && n.params.device && n.params.act) {
    return deviceAct(n.params.device, n.params.act)
  }
  if (k === 'close_entrances') return closeEntrances()
  if (k === 'advance_clock') return advance(1)
  if (k === 'switch_whole_sign') return switchWhole()
  if (k === 'recheck_connection') return recheck()
  if (k === 'reopen_entrances') return reopen()
  if (k === 'safe_rollback') return rollback()
  if (k.startsWith('confirm_clear_')) return confirmClear(segOf(k))
  if (k.startsWith('switch_sign_')) return switchSign(segOf(k))
  if (k.startsWith('drain_')) return drain(segOf(k), 1)
}
function runRecovery(r) {
  const k = r.key
  if (k.startsWith('drain_')) return drain(segOf(k), 1)
  if (k === 'retry_gate') return deviceAct('GATE_AB', 'close')
  if (k === 'manual_gate') {
    return call(() => api.post(`/api/direction-switch/orders/${o.value.id}/devices/GATE_AB/manual-confirm`,
      { state: 'closed', note: '排障后人工确认段间门关闭', ...ver() }), '段间门已人工确认关闭')
  }
  if (k === 'fallback_whole') return choose('whole')
  if (k.startsWith('reconcile_')) {
    toast(`请在 ${segOf(k)} 段卡片填写实际车数并提交人工复核`, 'info', 5000)
    document.getElementById('seg-card-' + segOf(k))?.scrollIntoView({ behavior: 'smooth' })
    return
  }
  if (k.startsWith('backfill_')) {
    toast('可在“任意车辆事件”中按缺失序号补传，或直接人工复核清点', 'info', 6000)
  }
}
</script>

<style scoped>
.dir-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 14px; }
.dir-card { border: 1px solid var(--line); border-radius: 12px; padding: 14px; text-align: center; background: #f8fafc; }
.dir-card.req { background: #eef2ff; border-color: #c7d2fe; }
.dir-card.ok { background: var(--green-weak); border-color: #bbf7d0; }
.dir-card.wait { background: var(--amber-weak); border-color: #fde68a; }
.dir-arrow { font-size: 34px; line-height: 1.1; margin: 4px 0; }
.dir-label { font-weight: 800; font-size: 14px; }
.dir-full { margin-top: 2px; }
@media (max-width: 900px) { .dir-grid { grid-template-columns: 1fr; } }

.next-box { display: flex; align-items: center; justify-content: space-between; gap: 16px;
  border: 1px solid #bfdbfe; background: var(--primary-weak); border-radius: 12px; padding: 14px 16px; }
.next-box.success { background: var(--green-weak); border-color: #bbf7d0; }
.next-box.danger { background: var(--red-weak); border-color: #fecaca; }
.next-box.amber { background: var(--amber-weak); border-color: #fde68a; }
.next-box.slate { background: var(--slate-weak); }
.next-danger { border-color: #fca5a5; }
.reconcile-inline { margin-top: 10px; }

.diagram-scroll { overflow-x: auto; padding-bottom: 6px; }
.diagram { display: grid; grid-template-columns: 150px 190px 110px 190px 150px; gap: 10px;
  align-items: stretch; min-width: 820px; }
.end-node, .seg-node, .gate-node { border: 2px solid var(--line); border-radius: 12px; padding: 12px;
  text-align: center; background: #fff; display: flex; flex-direction: column; }
.seg-node { min-height: 170px; }
.gate-node { justify-content: center; }
.node-title { font-weight: 800; font-size: 13px; }
.node-state { font-size: 12.5px; color: var(--ink-2); margin-top: 3px; }
.big-arrow { font-size: 40px; margin: 6px 0; }
.gate-icon { font-size: 34px; margin: 6px 0; }
.tone-green { border-color: #16a34a !important; background: #f0fdf4; }
.tone-blue { border-color: #2563eb !important; background: #eff6ff; }
.tone-amber { border-color: #d97706 !important; background: #fffbeb; }
.tone-red { border-color: #dc2626 !important; background: #fef2f2; }
.branch-slot { margin-top: auto; padding-top: 10px; position: relative; }
.branch-line { width: 2px; height: 14px; background: #94a3b8; margin: 0 auto; }
.branch-node { border: 1.5px dashed #94a3b8; border-radius: 10px; padding: 8px; }

.mile-row { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 16px; }
.mile { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; border: 1px dashed var(--line);
  border-radius: 10px; padding: 10px 12px; font-size: 13px; }
.mile.hit { border-style: solid; border-color: #16a34a; background: #f0fdf4; }
@media (max-width: 820px) { .mile-row { grid-template-columns: 1fr; } }

.basis-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 12px 0;
  background: var(--slate-weak); border-radius: 10px; padding: 10px; font-size: 13px; }
@media (max-width: 640px) { .basis-grid { grid-template-columns: repeat(2,1fr); } }
.reconcile-box { border-top: 1px dashed var(--line); margin-top: 12px; padding-top: 10px; }
.sm-count { width: 90px; }
.sm-input { width: 120px; padding: 4px 8px; font-size: 12px; }
.xs { width: 92px; padding: 4px 6px; font-size: 12px; }
.custom-event { border-top: 1px dashed var(--line); padding-top: 10px; }

.cmd-line { padding: 7px 0; border-bottom: 1px dashed var(--line); }
.log-line { padding: 8px 4px; border-bottom: 1px dashed var(--line); border-left: 3px solid var(--line);
  padding-left: 10px; margin-bottom: 4px; }
.log-line.success { border-left-color: var(--green); }
.log-line.warn { border-left-color: #d97706; background: #fffbeb; }
.log-line.danger { border-left-color: var(--red); background: #fef2f2; }
.log-min { font-size: 11.5px; font-weight: 700; margin-right: 8px; }
.log-actor { font-size: 11.5px; }
.log-msg { font-size: 13px; margin-top: 2px; }
.stale-row { background: #fef2f2; }
.btn.lg { padding: 10px 18px; font-size: 14px; }
</style>
