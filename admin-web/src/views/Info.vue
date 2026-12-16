<template>
  <div class="page handbook">
    <div class="page-head">
      <h1>飞刀帮 / 那豆在架 · V3 数据与运维内控手册</h1>
      <span class="sub">{{ d ? `数字来自当前库，统计于 ${time(d.generated_at)}（北京时间）。整页 5 分钟缓存，点右侧重新统计。` : '加载当前库的只读摘要。' }}</span>
      <span style="flex: 1" />
      <t-button variant="outline" :loading="loading" @click="load(true)">重新统计</t-button>
    </div>

    <nav class="toc" aria-label="手册目录">
      <button v-for="item in toc" :key="item.id" type="button" @click="scrollTo(item.id)">{{ item.n }} {{ item.label }}</button>
    </nav>

    <template v-if="d">
      <div class="grid stats">
        <div class="card stat" :title="num(d.listings_visible)"><div class="label">「节目 × 平台」在架记录</div><b>{{ wan(d.listings_visible) }}</b></div>
        <div class="card stat" :title="num(d.programs)"><div class="label">唯一节目</div><b>{{ wan(d.programs) }}</b></div>
        <div class="card stat"><div class="label">平台</div><b>{{ num(d.platforms) }}</b></div>
        <div class="card stat"><div class="label">检测任务</div><b>{{ num(d.tasks) }}</b></div>
        <div class="card stat"><div class="label">检测起始</div><b>{{ (d.detect_since || '—').slice(0, 7) }}</b></div>
        <div class="card stat"><div class="label">数据更新至</div><b>{{ d.data_updated_to || '—' }}</b></div>
      </div>

      <section id="monitor" class="card">
        <h2>运行监控与质量指标</h2>
        <p class="muted small">只读摘要，不含密钥、接口地址、桶名或连接串。Key 只显示已配置 / 未配置。缺截图数是全表 <span class="mono">source_frame_key</span> 为空的行，含隐藏和下架；不要和上面的对外在架条数直接相减。</p>
        <div class="grid metrics">
          <div class="card stat nest"><div class="label">待复核</div><b>{{ num(rs.pending) }}</b><span class="sub-line">前台不可见</span></div>
          <div class="card stat nest"><div class="label">AI 已下架</div><b>{{ num(rs.auto_rejected) }}</b><span class="sub-line">人工下架 {{ num(rs.manual_rejected) }}</span></div>
          <div class="card stat nest"><div class="label">缺截图</div><b>{{ num(d.missing_frame_count) }}</b><span class="sub-line">全表空路径</span></div>
          <div class="card stat nest"><div class="label">片名白名单</div><b>{{ num(d.whitelist_count) }}</b><span class="sub-line">短名放行后写入</span></div>
          <div class="card stat nest"><div class="label">Qwen 模型</div><b class="model">{{ rt.vlm_model || '—' }}</b><span class="sub-line">阈值 {{ thresholdText }}</span></div>
          <div class="card stat nest"><div class="label">每日限额 / 今日已用</div><b>{{ num(rt.vlm_daily_limit) }} / {{ num(rt.today_vlm_used) }}</b><span class="sub-line">北京时间自然日</span></div>
          <div class="card stat nest"><div class="label">VLM Key</div><b>{{ rt.vlm_api_key_configured ? '已配置' : '未配置' }}</b><span class="sub-line">变量 VLM_VERIFY_API_KEY</span></div>
          <div class="card stat nest"><div class="label">OCR 缓存 / 已有结论</div><b>{{ num(d.ocr_cache_count) }} / {{ num(d.ocr_ai_verified_count) }}</b><span class="sub-line">v3_listing_ocr</span></div>
        </div>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>复核状态</th><th>条数</th><th>前台</th></tr></thead>
            <tbody>
              <tr v-for="row in reviewRows" :key="row.state"><td class="mono">{{ row.state }}</td><td>{{ num(row.n) }}</td><td>{{ row.visible }}</td></tr>
            </tbody>
          </table>
        </div>
        <p class="muted small">{{ lastText }} 导入节奏：{{ d.import_schedule }}。自动复核目前没有定时器，需人工触发。</p>
      </section>

      <section id="formula" class="card">
        <h2>1 · 体系总览与口径公式</h2>
        <p>在架数据来自「视频消消乐」对各平台菜单的录屏和截图检测。检测结果经过延迟、复核后进入飞刀帮自己的数据库，再供小程序检索和交付。飞刀帮只读检测方导出的文件，不改对方的规则和数据。</p>
        <ul class="formula">
          <li><b>在架记录</b>：<span class="mono">status = published</span>，且 <span class="mono">publish_at</span> 不晚于统计时刻，且 <span class="mono">review_state</span> 不是 pending / auto_rejected / manual_rejected。数据配置若打开「没有截图不对外」，还要已有打码图 <span class="mono">blur_key</span>。这项默认关闭，截图不是上架门槛。</li>
          <li><b>唯一节目</b>：上面这批记录的 <span class="mono">program_name</span> 去重。</li>
          <li><b>平台 / 检测任务</b>：同一批里 <span class="mono">platform_raw</span>、<span class="mono">task_id</span> 各自去重。</li>
          <li><b>五类分布</b>：同一批按平台类型计数。类型只有有线 / IPTV / OTT / APP / 小程序；归不了的是「待分类」，有记录才出现在表里，人工归类后才对外。</li>
          <li><b>截图覆盖率</b>：对外可见记录里 <span class="mono">source_frame_key</span> 非空的条数 ÷ 在架记录。这和监控区的「缺截图」不是同一个分母。</li>
        </ul>
        <h3>五类平台分布与截图覆盖</h3>
        <div class="table-wrap">
          <t-table row-key="type" :data="typeRows" :columns="typeCols" size="small" table-layout="fixed">
            <template #cover="{ row }"><t-progress :percentage="row.pct" size="small" class="cover-bar" /></template>
          </t-table>
        </div>
        <p class="muted small">一条记录 = 一个节目在一个平台上被检测到在架。维权片单 {{ num(d.rights_titles) }} 部，命中后{{ d.rights_action === 'exclude' ? '不公开' : `延迟 ${d.delay_days} 天后公开` }}。当前等待公开 {{ num(d.listings_delayed) }} 条。</p>
        <h3>计费口径（以「价格配置」页为准）</h3>
        <div class="table-wrap">
          <t-table row-key="a" :data="priceRows" :columns="priceCols" size="small" table-layout="fixed" />
        </div>
      </section>

      <section id="pipeline" class="card">
        <h2>2 · 数据链路总览</h2>
        <p class="muted small">从左到右是一天的数据怎么进来。窄屏可横向滑动，步骤顺序不变。</p>
        <div class="flow-wrap">
          <ol class="flow">
            <li v-for="step in flow" :key="step.n">
              <span class="n">{{ step.n }}</span>
              <b>{{ step.title }}</b>
              <div class="who">责任：{{ step.who }}</div>
              <p>{{ step.fail }}</p>
            </li>
          </ol>
        </div>
      </section>

      <section id="sources" class="card">
        <h2>3 · 源文件、表结构与 13 列口径</h2>
        <p>在架「有没有这条节目 × 平台」以<b>片名平台矩阵</b>为准。截图路径和 OCR 元数据以<b>帧路径对照表</b>为准。对不齐时：矩阵里有、对照表没有路径的，记录照常在架，计入缺截图，不因此下架。</p>
        <h3>片名平台矩阵</h3>
        <p>逻辑对象键由 <span class="mono">NADOU_W3_MATRIX_KEY</span> 决定，默认落在导出目录下的「片名平台矩阵.csv」（UTF-8，可带 BOM）。矩阵一直扫的是 <span class="mono">data.js</span> 全量 OCR，覆盖约 33.85 万个片名。一行是一个节目在一个平台上的汇总，决定在架与否，不是逐帧明细。列固定为下面 5 个。33.85 万是导出侧片名规模，不是本页顶部的实时在架条数。</p>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>列</th><th>含义</th></tr></thead>
            <tbody>
              <tr><td>节目名称</td><td>归一前的片名。入库时去空格、书名号，统一全角半角，英文名和又名并到正名。</td></tr>
              <tr><td>平台</td><td>平台原始名，再归入五类。归不了的进待分类。</td></tr>
              <tr><td>出现帧数</td><td>该节目在该平台被看到的帧次数，不作为唯一键。</td></tr>
              <tr><td>task_id列表</td><td>逗号分隔的检测任务号。唯一键仍是「节目 + 平台」，任务号用来对日期和截图。</td></tr>
              <tr><td>覆盖平台数</td><td>导出侧的平台覆盖计数，入库不拿它做去重。</td></tr>
            </tbody>
          </table>
        </div>
        <h3>帧路径对照表</h3>
        <p>逻辑键 <span class="mono">NADOU_W3_FRAMES_INDEX_KEY</span>，默认「节目_平台_帧路径对照.csv」。旧版 cron 输出是片单 consensus 口径，约 5.8 万行，对应约 2,118 个维权片名。新版才是全量 OCR 口径：百余万行，与矩阵对齐，覆盖全量 OCR 片名。一行是一次帧命中，用节目名称 + 平台 + task_id 关联，同一组合保留时间点更早的那条。<b>帧 URL 列只读后丢弃</b>，不入库、不返回给小程序。文件里可以带 <span class="mono">schema_version</span>（当前为 3），它是版本标记，不算下面 13 个业务列。<span class="mono">ocr_text</span> 是可选列，缺了照常导入，也可以靠不输出这一列把表瘦下来。</p>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>列</th><th>类别</th><th>含义</th></tr></thead>
            <tbody>
              <tr v-for="col in frameCols" :key="col.name"><td class="mono">{{ col.name }}</td><td>{{ col.kind }}</td><td>{{ col.mean }}</td></tr>
            </tbody>
          </table>
        </div>
        <p class="muted small">可选 OCR 列缺列、空串、null / none / nan 都当成没有：不报错，也不据此拦截。对照表缺失时才退回读 frames_manifest.json；只读前缀上这份清单经常被拒绝，不要把它当主路径。</p>
        <h3>任务列表</h3>
        <p>逻辑键 <span class="mono">NADOU_W3_TASKS_KEY</span> 与 <span class="mono">NADOU_W3_TASKS_LATEST_KEY</span>，默认「任务列表.csv」和「task_status_latest.csv」，后者补进前者。只用 <span class="mono">status=done</span>，测试任务（文件名带 test_ / quick_test 一类）不入库。展示日期优先取录屏文件名上的日期，没有则用完成时间。增量游标用完成时间，接在上一次成功批次之后。</p>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>列</th><th>含义</th></tr></thead>
            <tbody>
              <tr><td>task_id</td><td>检测任务号，和矩阵、对照表对齐。</td></tr>
              <tr><td>filename</td><td>录屏文件名。展示用的上架日期从这里解析。</td></tr>
              <tr><td>completed_at</td><td>任务完成时间。增量入库的游标。</td></tr>
              <tr><td>网络类型</td><td>公网 / 专网等。没有时按文件名里的 IPTV 等词归类，否则待分类。</td></tr>
              <tr><td>status</td><td>只采用 done。未完成的计入批次说明，不进在架表。</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section id="review" class="card">
        <h2>4 · 双阶段清洗与 Qwen3.5-OCR 自动复核</h2>
        <p>阶段一在导入时用规则把可疑行标成 pending，前台立刻不可见，行不删除。阶段二由视觉模型看截图。当前<b>没有定时器</b>，必须人工执行 <span class="mono">python -m nadou v3-auto-verify</span>。未配置 <span class="mono">VLM_VERIFY_API_KEY</span> 时命令直接退出，不会静默跳过。</p>
        <h3>R1–R4（命中且不在白名单才拦截）</h3>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>规则</th><th>拦截</th><th>放过</th></tr></thead>
            <tbody>
              <tr><td>R1 截断或非标题</td><td>上游 <span class="mono">truncated</span> 为真；或文字来源含海报、菜单、导航、栏目、banner、tab。</td><td>来源是「标题 / title」，或该列为空。空列不当成截断。</td></tr>
              <tr><td>R2 同屏更长名</td><td>片名去掉空格后不超过 3 个字，且同一张截图里有以它开头或结尾的更长节目名。例：同屏有「少年康熙」时，「康熙」拦截。</td><td>超过 3 个字的完整片名，例如「正常的长剧名」。更长的那条本身不因本规则拦截。</td></tr>
              <tr><td>R3 省略号结尾</td><td>节目名或标题以 …、...、。。或 ··· 结尾。</td><td>省略号后面还有出品方或平台名，例如「…… 未来电视」，不算结尾。</td></tr>
              <tr><td>R4 单字</td><td>去掉空格后只剩一个字，且不在白名单。例：「囧」。</td><td>同一单字已经在白名单里。白名单命中时四条规则都不拦截。</td></tr>
            </tbody>
          </table>
        </div>
        <h3>7 种 review_state</h3>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>状态</th><th>含义</th><th>前台</th><th>怎么来、往哪走</th></tr></thead>
            <tbody>
              <tr v-for="row in stateGuide" :key="row.state"><td class="mono">{{ row.state }}</td><td>{{ row.mean }}</td><td>{{ row.show }}</td><td>{{ row.flow }}</td></tr>
            </tbody>
          </table>
        </div>
        <p class="muted small">已有终结结论（auto_* 或 manual_*）且截图键没变时，重新导入不会冲掉结论。截图键变了，旧结论作废，按新图重新过规则。</p>
        <h3>四种判定与 0.85 阈值</h3>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>verdict</th><th>含义</th><th>置信度 ≥ 阈值（默认 0.85）</th><th>低于阈值或 uncertain</th></tr></thead>
            <tbody>
              <tr><td class="mono">match</td><td>画面标题原文和片名完全一致，且不是更长片名的一段。</td><td>auto_approved。不超过 3 字的短名写入白名单。</td><td>保持 pending</td></tr>
              <tr><td class="mono">truncated</td><td>片名只是更长标题的一段，或标题被省略号截断。</td><td>画面上有逐字可读的完整片名则改名为 auto_renamed；目标节目+平台已存在则本条 auto_rejected 并注明已归并。没有完整片名则 auto_rejected。</td><td>保持 pending</td></tr>
              <tr><td class="mono">mismatch</td><td>标题区没有这个片名，或只出现在海报美术字、被裁掉的海报上。</td><td>auto_rejected</td><td>保持 pending</td></tr>
              <tr><td class="mono">uncertain</td><td>画面太糊，或回复不是合规 JSON。</td><td>仍然 pending。uncertain 不因高分放行。</td><td>保持 pending</td></tr>
            </tbody>
          </table>
        </div>
        <h3>防幻觉、缓存、白名单</h3>
        <ul class="formula">
          <li><b>引用原文</b>：match 必须带 title_seen，且和片名逐字对齐（忽略空白和符号）。对不上就降成 uncertain，不放行。</li>
          <li><b>省略号不补全</b>：truncated 的引用或理由里出现省略号时，模型给出的 full_title 一律作废，不允许它自己把后半截补上。</li>
          <li><b>同图同名缓存</b>：<span class="mono">v3_listing_ocr</span> 以（截图键, 片名）唯一。同一模型已经有结论就不再调用。换模型会重算。<span class="mono">--dry-run</span> 不写缓存、不写计数、不写白名单、不改复核状态。</li>
          <li><b>白名单进化</b>：AI 高置信 match 的短名，或后台「撤销误判」的短名，写入 <span class="mono">v3_title_whitelist</span>。之后导入命中白名单就不再拦截；原先只因规则 pending、且还没有人工/模型署名的行，会在后续导入里放回 ok。</li>
          <li><b>每日熔断</b>：调用次数记在 <span class="mono">v3_ai_verify_usage</span>，按北京时间自然日。到达 <span class="mono">VLM_VERIFY_DAILY_LIMIT</span>（默认 500）就停，剩下的继续 pending。</li>
        </ul>
      </section>

      <section id="cos" class="card">
        <h2>5 · COS 存储、截图读取顺序与生命周期</h2>
        <p>读图不写任何桶。顺序固定为三级，前一级有内容就停：</p>
        <ol class="formula">
          <li><b>目标桶</b>：<span class="mono">NADOU_V3_COS_*</span> 配齐后的业务对象存储。未配齐时退到本地目录 <span class="mono">NADOU_V3_LOCAL_STORAGE_DIR</span>。这里放已经拷进来的截图、打码图。</li>
          <li><b>本地目录</b>：<span class="mono">NADOU_W3_SOURCE_DIR</span> 拼上对象键。路径必须落在这个目录里面。</li>
          <li><b>只读源桶</b>：<span class="mono">NADOU_W3_COS_*</span> 四项都配齐才发只读 GET。飞刀帮不往这个桶写。</li>
        </ol>
        <p>公开的帧 URL 不参与读取，也不下发给小程序。</p>
        <h3>逻辑目录（不是真实桶名）</h3>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>逻辑位置</th><th>用途</th></tr></thead>
            <tbody>
              <tr><td class="mono">w2-index-export/片名平台矩阵.csv</td><td>片单矩阵。可用环境变量改键，不在本页展示改完后的真实键。</td></tr>
              <tr><td class="mono">w2-index-export/节目_平台_帧路径对照.csv</td><td>帧路径对照表。新版是全量 OCR；旧 cron 是约 5.8 万行的片单口径。</td></tr>
              <tr><td class="mono">w2-index-export/任务列表.csv</td><td>任务目录。</td></tr>
              <tr><td class="mono">w2-index-export/task_status_latest.csv</td><td>任务状态补丁，合并进任务目录。</td></tr>
              <tr><td class="mono">w2-index-export/frames/…</td><td>帧对象的现行逻辑前缀，由 NADOU_W3_FRAMES_PREFIX 决定。</td></tr>
              <tr><td class="mono">OCR图片/&lt;任务&gt;/&lt;帧文件&gt;</td><td>老批次前缀。新导入不应再依赖它。</td></tr>
              <tr><td class="mono">db-backup/</td><td>数据库备份对象前缀，变量 NADOU_BACKUP_COS_PREFIX，默认这个名字。</td></tr>
            </tbody>
          </table>
        </div>
        <h3>365 天清理、停用与永久目录</h3>
        <p>老批次把截图放在 <span class="mono">OCR图片/</span>。该前缀曾经有 365 天生命周期：到期对象被删掉，库里的键还在，三级读取都变成 404。运维现状是这条清理已经停用，仓库代码里也不再按天数删除业务截图。</p>
        <p>迁移方案：还能读到的对象改存到不设 365 天删除的永久逻辑目录（现行帧前缀），把 <span class="mono">source_frame_key</span> 改到新键；旧键只留到迁移完成。改键命令在手册第 8.4 节，人工执行，还没有做成定时任务。</p>
        <p><b>已知不可恢复的 2 个老任务：</b>它们的截图只存在于 <span class="mono">OCR图片/</span>，并且在清理停用之前已经被删掉。目标桶、本地目录、只读源桶都补不回来。在架行可以保留，截图保持缺失。不要为这两条反复跑拷贝，也不要改生产表碰运气。任务编号属于生产明细，本页和仓库文档都不记录。</p>
      </section>

      <section id="ops" class="card">
        <h2>6 · 后台人工处理</h2>
        <p>打开 <router-link to="/listings">在架查询</router-link>。在架表很大，不加条件不会列出。关键词至少 2 个字，或先选状态。</p>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>筛选项</th><th>实际条件</th><th>标准操作</th></tr></thead>
            <tbody>
              <tr><td>AI 待核验</td><td>review_state = pending</td><td>先看复核理由。确认是正常短名：点「撤销误判」。确认是截断或识别错：点「下架」并写原因。</td></tr>
              <tr><td>AI 已下架</td><td>review_state = auto_rejected</td><td>模型判过不符或无法还原。若是误伤，点「撤销误判」，状态变为人工放行，短名进白名单。这不改变 status。</td></tr>
              <tr><td>AI 已放行</td><td>auto_approved 或 auto_renamed</td><td>抽查改名是否正确。投诉或明显错误时用「下架」，那是把 status 标成 excluded，数据仍在。</td></tr>
              <tr><td>已下架</td><td>status = excluded</td><td>这是上下架状态，和复核状态不是同一个开关。点「恢复上架」回到 published。恢复上架不会自动改 review_state。</td></tr>
            </tbody>
          </table>
        </div>
        <ul class="formula">
          <li><b>下架</b>：仅管理员。原因必填（权利人投诉、节目名识别错误、平台识别错误、重复记录、其他）。其他必须写补充说明。小程序马上搜不到。操作进审计日志。</li>
          <li><b>恢复上架</b>：针对已下架（status）。重新出现在搜索里，仍受复核状态和维权延迟约束。</li>
          <li><b>撤销误判</b>：仅当状态是 pending、auto_rejected 或 manual_rejected。写成 manual_approved。不超过 3 个字的名字同时加入白名单，以后导入不再拦截。</li>
          <li><span class="mono">manual_rejected</span> 是状态机里的人工隐藏态，前台不可见。在架查询页上的「下架」按钮写的是 status，不会把复核状态改成 manual_rejected。看到这个状态时，用「撤销误判」恢复可见。</li>
        </ul>
        <p class="muted small">待分类平台、入库失败和本批待复核条数在 <router-link to="/data">数据入库</router-link>。展开批次看「待复核拦截」。</p>
      </section>

      <section id="cron" class="card">
        <h2>7 · 定时任务</h2>
        <p class="muted small">时间都按北京时间理解。未写时区的定时器走主机本地时钟，生产主机应按北京时间。本页不记录某台机器是否已经 enable，以部署机的定时器状态为准。失败任务走告警单元，告警地址只放在环境变量里。</p>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>名称</th><th>频率</th><th>作用</th><th>启用</th><th>排查</th></tr></thead>
            <tbody>
              <tr v-for="job in jobs" :key="job.name"><td>{{ job.name }}</td><td>{{ job.when }}</td><td>{{ job.what }}</td><td>{{ job.on }}</td><td class="mono">{{ job.where }}</td></tr>
            </tbody>
          </table>
        </div>
        <p>片单识别服务：<b>{{ d.recognize?.service_configured ? '已接入' : '未接入' }}</b>。任务 {{ num(d.recognize?.jobs_total) }} 个，已确认 {{ num(d.recognize?.jobs_confirmed) }} 个，升级人工 {{ num(d.recognize?.jobs_escalated) }} 个。源文件保留 30 天，识别结果保留 90 天，由识别清理任务执行。</p>
        <h3>订单钉钉通知</h3>
        <p>后台不在页面里弹下单提醒。订单变动写入发件箱，由每分钟的发送任务推到另一个钉钉群，和失败告警不是同一个机器人。开关是 <span class="mono">NADOU_BIZ_NOTIFY_ENABLED</span>，默认关。开关关闭或未配置时，发件箱行标成跳过，打开开关后不补发。</p>
        <ul class="formula">
          <li><b>逐条</b>：委托取证付款、获取来源付款、支付异常、退款、后台调灵石、取证超时退款。同一笔退款的发起和到账合成一条。</li>
          <li><b>合并</b>：灵石购买在 5 分钟内超过 3 条时合成一条。群消息每分钟最多 15 条，多出来的再合成一条。</li>
          <li><b>每天 09:00</b>：昨日红包发出、领取、退回的笔数和灵石，解锁次数，充值与取证金额，以及 3 天内到期的取证。红包数字直接查库。</li>
          <li><b>不推</b>：未付款、员工接单和备注本身、邀请奖励。昵称打码。不出现完整手机号、openid、unionid、IP 或密钥。</li>
          <li><b>工作通知</b>：委托取证、获取来源和支付异常发钉钉工作通知，不再默认建钉钉待办。执行人写在 <span class="mono">NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS</span>。AppKey、AppSecret 或执行人为空时只跳过这条通知，群消息照常。接单、完成、未取回、退款，以及支付异常被处理后，对应通知标为完成。通知失败不影响接单。取证的档位和截止时间读订单快照：在售是一周和 48 小时，旧单按自己的小时数。每日汇总的「3 天内到期」是未交付退款期限临近，不是交付时效。</li>
        </ul>
      </section>

      <section id="files" class="card">
        <h2>8 · 目录、核心文件与环境变量</h2>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>路径</th><th>职责</th></tr></thead>
            <tbody>
              <tr v-for="file in files" :key="file.path"><td class="mono">{{ file.path }}</td><td>{{ file.role }}</td></tr>
            </tbody>
          </table>
        </div>
        <h3>环境变量</h3>
        <p class="muted small">只列名字、代码默认和用途。密钥默认是空。接口地址、连接串、告警地址、桶的真实名字都不抄进本页。生产值只存在于部署环境。</p>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>变量</th><th>默认</th><th>用途</th></tr></thead>
            <tbody>
              <tr v-for="row in envs" :key="row.name"><td class="mono">{{ row.name }}</td><td>{{ row.def }}</td><td>{{ row.use }}</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section id="backup" class="card">
        <h2>9 · 备份恢复、命令速查与红线</h2>
        <ul class="formula">
          <li><b>保留</b>：本地备份目录默认保留最近 7 份自定义格式转储和校验文件。对象存储上的保留靠桶的生命周期，不在应用里删历史备份。</li>
          <li><b>先新库、后切换</b>：恢复演练只允许进入一个新建的空库。核对在架条数、复核分布和一笔只读检索之后，才讨论是否切换。切换本身是另一次变更，不在本页执行。</li>
          <li><b>校验</b>：转储写成后先做目录清单检查，再上传。上传后核对对象大小。任一步失败都不要把残文件当成可恢复备份。</li>
        </ul>
        <h3>命令</h3>
        <p class="muted small">在应用环境里执行。先看 --dry-run 或默认只读输出，再加写入参数。DIR 是本地导出目录，不要写成内网地址。</p>
        <pre class="cmd">{{ commands }}</pre>
        <h3>禁止行为</h3>
        <div class="table-wrap">
          <table class="sheet danger">
            <thead><tr><th>禁止</th><th>后果</th></tr></thead>
            <tbody>
              <tr v-for="row in bans" :key="row.ban"><td>{{ row.ban }}</td><td>{{ row.why }}</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <section id="trouble" class="card">
        <h2>10 · 故障速查、路线图与修订日志</h2>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>现象</th><th>先看</th><th>然后</th></tr></thead>
            <tbody>
              <tr v-for="row in troubles" :key="row.sym"><td>{{ row.sym }}</td><td>{{ row.look }}</td><td>{{ row.next }}</td></tr>
            </tbody>
          </table>
        </div>
        <h3>演进路线</h3>
        <ol class="formula">
          <li>自动复核定时化：仍保留每日限额，上线前用 --dry-run 和 --limit 演练。现在必须人工触发。</li>
          <li>首帧迁入永久逻辑目录：用手册第 8.4 节人工改键，确认一批后再考虑定时。不碰已经 404 的 2 个老任务。</li>
          <li>全量对照表瘦身：在架表继续一行节目×平台；历史帧留在导出侧，不把每一帧都写进在架表。</li>
        </ol>
        <h3>修订日志（新的在前）</h3>
        <div class="table-wrap">
          <table class="sheet">
            <thead><tr><th>日期</th><th>变更</th></tr></thead>
            <tbody>
              <tr><td>2026-12-14</td><td>增加改写老帧路径和按日志回滚。只改 source_frame_key，不改复核状态。</td></tr>
              <tr><td>2026-12-14</td><td>订单钉钉分级通知和待办。群机器人与失败告警分开。待办只覆盖委托取证、获取来源和支付异常。</td></tr>
              <tr><td>2026-12-13</td><td>数据说明页改为本手册。概览接口增加复核条数、缺截图、白名单、OCR 缓存和运行摘要。摘要不含密钥。</td></tr>
              <tr><td>2026-12-12</td><td>复核状态机、四条规则、Qwen 判定、同图同名缓存和短名白名单落地。导入改为每 2000 行提交一块。读图固定为目标桶、本地目录、只读源桶。</td></tr>
              <tr><td>2026-11-29</td><td>矩阵按五列口径入库。任务列表提供文件名日期和完成时间游标。</td></tr>
              <tr><td>2026-11-28</td><td>对外可见与打码字段口径确定。未解锁结果不带平台明文和帧地址。</td></tr>
            </tbody>
          </table>
        </div>
        <p class="muted small">使用时请记得：检测是某一时刻的在架证据，不保证现在仍在架；片名来自画面识别，可能有误；截图上的日期可能被改过。正式维权以委托取证为准。命令级步骤、演练顺序和排障清单见仓库 <span class="mono">docs/v3-数据运维手册.md</span>。</p>
      </section>
    </template>
  </div>
</template>
<script setup>
import { C } from '../components/table.js';
import { computed, onMounted, ref } from 'vue';
import { MessagePlugin } from 'tdesign-vue-next';
import { call } from '../api.js';
import { CHANNEL, PLATFORM_TYPES, UNLOCK_SCOPE, optionLabel } from '../dict.js';
import { time } from '../format.js';

const d = ref(null);
const loading = ref(false);
const num = (n) => (n == null ? '—' : Number(n).toLocaleString('zh-CN'));
const wan = (n) => (n == null ? '—' : n >= 10000 ? '约 ' + (n / 10000).toFixed(n >= 1000000 ? 0 : 1).replace(/\.0$/, '') + ' 万' : num(n));
const yuanFen = (fen) => '¥' + (fen / 100).toFixed(fen % 100 ? 2 : 0);
const toc = [
  { id: 'monitor', n: '0', label: '运行监控' },
  { id: 'formula', n: '1', label: '口径公式' },
  { id: 'pipeline', n: '2', label: '数据链路' },
  { id: 'sources', n: '3', label: '源文件与 13 列' },
  { id: 'review', n: '4', label: '规则与复核' },
  { id: 'cos', n: '5', label: '存储与生命周期' },
  { id: 'ops', n: '6', label: '人工处理' },
  { id: 'cron', n: '7', label: '定时任务' },
  { id: 'files', n: '8', label: '目录与变量' },
  { id: 'backup', n: '9', label: '备份与红线' },
  { id: 'trouble', n: '10', label: '排障与修订' },
];
const typeCols = [
  C.tag('type', '类型', 120),
  C.num('n', '在架记录', { width: 160 }),
  C.num('f', '有截图', { width: 160 }),
  C.fixed('cover', '截图覆盖', 400, { className: 'cover-col' }),
];
const typeRows = computed(() => [...PLATFORM_TYPES, '待分类'].filter((t) => t !== '待分类' || (d.value.by_type || {})[t]).map((t) => {
  const n = (d.value.by_type || {})[t] || 0, f = (d.value.frames_by_type || {})[t] || 0;
  return { type: t, n: n ? num(n) : '暂无记录', f: num(f), pct: n ? Math.round((f / n) * 1000) / 10 : 0 };
}));
const lastText = computed(() => (d.value.last_import ? `最近一次成功入库：${time(d.value.last_import.finished_at)}，新增 ${num(d.value.last_import.rows_new)}、更新 ${num(d.value.last_import.rows_updated)}。` : '还没有成功的入库批次。'));
const rs = computed(() => d.value.review_stats || {});
const rt = computed(() => d.value.runtime_config || {});
const thresholdText = computed(() => (rt.value.vlm_confidence_threshold == null ? '—' : String(rt.value.vlm_confidence_threshold)));
const reviewRows = computed(() => [
  ['ok', '可见', '未经复核的正常记录'],
  ['pending', '不可见', '规则命中或模型拿不准'],
  ['auto_approved', '可见', '模型放行'],
  ['auto_renamed', '可见', '模型改成完整片名'],
  ['auto_rejected', '不可见', '模型下架'],
  ['manual_approved', '可见', '人工撤销误判'],
  ['manual_rejected', '不可见', '人工复核下架'],
].map(([state, visible]) => ({ state, visible, n: rs.value[state] || 0 })));
const priceCols = [C.tag('a', '动作', 120), C.wrap('b', '计费', 220), C.wrap('c', '说明', 420)];
const priceRows = computed(() => {
  const p = d.value.pricing || {};
  return [
    { a: '搜索', b: '免费', c: '按片单或节目名匹配。' },
    { a: '解锁', b: `每个节目 ${p.unlock_beans} 灵石`, c: `APP 平台免费看，其他平台扣灵石。${optionLabel(UNLOCK_SCOPE, p.unlock_scope)}` },
    { a: '查看来源', b: `每条 ${yuanFen(p.source_unit_fen || 0)}，同平台 ${p.source_bulk_min || 2} 条起每条 ${yuanFen(p.source_bulk_fen || 0)}`, c: '只走微信支付，灵石不能抵。交付前和已交付都可以全额退；已交付的退款不收回已获取的内容。' },
    { a: '委托取证', b: (p.evidence_tiers || []).map((t) => `${t.title} ${yuanFen(t.amount_fen)}`).join('；'), c: `只走微信支付；取证失败扣 ${yuanFen(p.evidence_fail_fee_fen || 0)}，其余原路退回。` },
    { a: '灵石', b: `1 灵石 = ${yuanFen(p.gem_fen || 0)}${(p.gem_packages || []).filter((t) => t.on_sale !== false).map((t) => `；${t.title} ${t.beans} 颗 ${yuanFen(t.amount_fen)}`).join('')}`, c: `长期有效。苹果 ${CHANNEL[p.recharge_channel_ios] || '—'}，安卓 ${CHANNEL[p.recharge_channel_android] || '—'}。` },
  ];
});
const flow = [
  { n: '1', title: '大刀全量导出', who: '检测方', fail: '当天没有新文件时，飞刀帮继续用上一批成功数据，不改对方库。' },
  { n: '2', title: 'COS 中转', who: '只读源桶的逻辑目录', fail: '矩阵缺失则本批失败，游标不前进。线上仍是上一批。' },
  { n: '3', title: '每日 04:30 增量入库', who: 'v3-w3-import，每 2000 行提交一块', fail: '中途失败可重跑。游标只在整批成功时推进，分块写入靠幂等合并。' },
  { n: '4', title: 'R1–R4 规则拦截', who: '导入器', fail: '命中的新行变成待复核并隐藏，计入本批待复核条数。不删行。' },
  { n: '5', title: 'Qwen3.5-OCR 自动复核', who: '人工触发，无定时任务', fail: '没跑、限额用尽或拿不准时保持待复核。失败不会被当成放行。' },
  { n: '6', title: '人工终审', who: '在架查询页', fail: '误判用撤销误判；投诉用下架。两种操作都留审计日志。' },
  { n: '7', title: '小程序检索与读图', who: '搜索接口 + 三级读图', fail: '只返回可见记录。截图按目标桶、本地目录、只读源桶读取，读不到就显示无图。' },
];
const frameCols = [
  { name: '节目名称', kind: '必填', mean: '和矩阵同一套归一。关联键的第一段。' },
  { name: '平台', kind: '必填', mean: '平台原始名。大小写和全角半角对不上时还有一层不区分大小写的回退。' },
  { name: 'task_id', kind: '必填', mean: '检测任务号。和节目、平台组成优先查找键。' },
  { name: '时间点', kind: '索引', mean: '帧在录屏中的时间。同一键保留更早的一条。' },
  { name: '帧路径', kind: '必填', mean: '对象键，写入 source_frame_key。不要带公开访问地址。' },
  { name: '帧URL', kind: '索引', mean: '只为识别列名而读取，随即丢弃。锁定和未锁定的接口都不返回它。' },
  { name: 'ocr_text', kind: '可选 OCR', mean: '上游整段 OCR 文本。缺了当没有。' },
  { name: 'title_text', kind: '可选 OCR', mean: '标题区文字。R3 也会看它是否以省略号结尾。' },
  { name: 'truncated', kind: '可选 OCR', mean: '上游是否标记标题被截断。真值才触发 R1。' },
  { name: 'full_title_guess', kind: '可选 OCR', mean: '上游对完整片名的猜测。只作元数据，不直接改在架片名。' },
  { name: 'bbox', kind: '可选 OCR', mean: '文字框。空着不拦截。' },
  { name: 'text_source', kind: '可选 OCR', mean: '文字来自标题区还是海报、菜单。非标题触发 R1。' },
  { name: 'confidence', kind: '可选 OCR', mean: '上游置信度。不是 Qwen 的 0.85 阈值，缺了不拦截。' },
];
const stateGuide = [
  { state: 'ok', mean: '正常，存量默认都是它', show: '可见', flow: '导入未命中规则，或短名在白名单。截图更换且新图不再可疑时也会回到这里。' },
  { state: 'pending', mean: '规则命中，或模型不确定、置信度不足', show: '不可见', flow: '等自动复核或人工撤销误判。模型署过名的 pending 不会被下次导入悄悄放行。' },
  { state: 'auto_approved', mean: '模型高置信认定片名一致', show: '可见', flow: 'match 且达到阈值。短名同时进白名单。' },
  { state: 'auto_renamed', mean: '模型还原出完整片名并改名', show: '可见', flow: 'truncated 且完整片名在画面上逐字可读。原名写在复核理由里。' },
  { state: 'auto_rejected', mean: '模型认定不符，或截断但无法还原', show: '不可见', flow: '也包括「应改名但目标节目+平台已存在」的归并。误伤走撤销误判。' },
  { state: 'manual_approved', mean: '人工确认可以对外', show: '可见', flow: '在架查询的「撤销误判」。不改 status，不改片名。' },
  { state: 'manual_rejected', mean: '复核意义上的人工隐藏', show: '不可见', flow: '前台不展示。页面上的「下架」按钮改的是 status，不是这个状态。' },
];
const jobs = [
  { name: '红包清扫', when: '每天 03:00', what: '退回过期未领红包。', on: '应启用', where: 'ops/v3/gift-sweep.timer' },
  { name: '每日备份', when: '每天 03:30，最多随机推迟 5 分钟', what: '自定义格式转储，本地留 7 份，再上传到备份前缀。', on: '应启用', where: 'ops/v3/nadou-backup.timer' },
  { name: '识别清理', when: '每天 03:40', what: '片单源文件超过 30 天、结果超过 90 天则清理。命令带 --apply。', on: '应启用', where: 'ops/v3/recognize-cleanup.timer' },
  { name: 'w3 导入', when: '每天 04:30（东京 05:30）', what: '增量入库，默认不拷截图。分块提交。', on: '应启用', where: 'ops/v3/w3-import.timer' },
  { name: '取证超时', when: '每天 03:17', what: '列出超期取证单。只有自动退款开关打开时 --apply 才会退款。', on: '默认不启用', where: 'ops/v3/evidence-timeout.timer' },
  { name: '订单通知发送', when: '每分钟', what: '发送发件箱里的订单群消息和钉钉工作通知。钉钉失败只重试这一行。', on: '应启用', where: 'ops/v3/biz-notify-drain.timer' },
  { name: '关闭未支付订单', when: '每天 03:40', what: '超过 7 天未支付的订单自动关闭。单元文件在仓库，生产未安装。', on: '部署时再启用', where: 'ops/v3/close-unpaid.timer' },
  { name: '订单每日汇总', when: '每天 09:00', what: '昨日红包、解锁、充值和取证，以及 3 天内到期的取证。', on: '应启用', where: 'ops/v3/biz-notify-daily.timer' },
  { name: 'W2 拉取', when: '每小时第 23 分，最多随机推迟 1 分钟', what: '兼容链：把索引导出拉到中转。不替代 v3 导入。', on: '兼容保留', where: 'ops/w2-sync-puller/sync-puller.timer' },
  { name: 'W2 导入', when: '每小时第 43 分，最多随机推迟 1 分钟', what: '兼容链：旧索引导入。在架主链路是每天 04:30 的 v3 导入。', on: '兼容保留', where: 'ops/w2-sync-puller/w2-import.timer' },
  { name: '查询保留', when: '独立进程，默认每 24 小时只读统计', what: '统计到期的用户查询。真正删除要备份后再显式加 --apply。', on: '默认不启用', where: 'docker-compose 的 query-retention 档' },
];
const files = [
  { path: 'src/nadou/v3/ingest.py', role: '矩阵入库、去重、分块提交、R1–R4。' },
  { path: 'src/nadou/v3/w3_import.py', role: '每日导入、拷贝截图、维权片单导入。' },
  { path: 'src/nadou/v3/frames_index.py', role: '对照表 13 列解析，丢弃帧 URL。' },
  { path: 'src/nadou/v3/frames_source.py', role: '目标桶 → 本地目录 → 只读源桶。' },
  { path: 'src/nadou/v3/fill_frames.py', role: '只给空的 source_frame_key 补路径。' },
  { path: 'src/nadou/v3/listing_review.py', role: '7 种状态、四条规则、白名单。' },
  { path: 'src/nadou/v3/auto_verify.py', role: 'Qwen 调用、防幻觉、缓存和限额。' },
  { path: 'src/nadou/v3/scan_suspect.py', role: '存量可疑片名扫描，只标记不删除。' },
  { path: 'src/nadou/v3/data_overview.py', role: '本页数字，5 分钟缓存。' },
  { path: 'src/nadou/v3/models.py', role: '在架、OCR 缓存、白名单、调用计数等表。' },
  { path: 'src/nadou/config.py', role: '环境变量定义。密钥用 SecretStr，不进日志。' },
  { path: 'admin-web/src/views/Info.vue', role: '本手册页面。' },
  { path: 'admin-web/src/views/Data.vue', role: '入库批次，展开行展示待复核条数。' },
  { path: 'admin-web/src/views/Listings.vue', role: '在架查询、下架、恢复上架、撤销误判。' },
  { path: 'src/nadou/v3/biz_notify.py', role: '订单钉钉通知、待办和每日汇总。' },
  { path: 'ops/v3/', role: '红包、备份、识别清理、w3 导入、取证超时、订单通知的定时单元。' },
  { path: 'ops/w2-sync-puller/', role: 'W2 兼容拉取与导入。' },
  { path: 'docs/v3-数据运维手册.md', role: '命令、演练和排障清单。' },
  { path: 'docs/v3-auto-verify.md', role: '自动复核的设计说明。' },
];
const envs = [
  { name: 'VLM_VERIFY_API_KEY', def: '空', use: '自动复核密钥。空则命令退出。页面只显示已配置 / 未配置。' },
  { name: 'VLM_VERIFY_MODEL', def: 'qwen3.5-ocr', use: '视觉模型名。页面展示当前生效值。' },
  { name: 'VLM_VERIFY_DAILY_LIMIT', def: '500', use: '北京时间每日最多调用次数。' },
  { name: 'VLM_VERIFY_CONFIDENCE_THRESHOLD', def: '0.85', use: '达到才自动放行、改名或下架。' },
  { name: 'VLM_VERIFY_BASE_URL', def: '不抄写', use: '兼容模式视觉接口。地址只留在环境里。' },
  { name: 'NADOU_W3_COS_SECRET_ID', def: '空', use: '只读源桶凭证前半。四项齐全才读源桶。' },
  { name: 'NADOU_W3_COS_SECRET_KEY', def: '空', use: '只读源桶凭证后半。' },
  { name: 'NADOU_W3_COS_BUCKET', def: '空', use: '只读源桶名。禁止写入页面、文档和日志。' },
  { name: 'NADOU_W3_COS_REGION', def: '代码内默认地域', use: '只读源桶地域。不在本页展开具体代号。' },
  { name: 'NADOU_W3_SOURCE_DIR', def: '空', use: '本地导出目录，读图第二级。' },
  { name: 'NADOU_W3_MATRIX_KEY', def: '导出目录下的矩阵文件名', use: '矩阵对象键。' },
  { name: 'NADOU_W3_FRAMES_INDEX_KEY', def: '导出目录下的对照表文件名', use: '帧路径对照表对象键。' },
  { name: 'NADOU_W3_FRAMES_PREFIX', def: 'w2-index-export', use: '帧对象逻辑前缀。' },
  { name: 'NADOU_W3_TASKS_KEY', def: '导出目录下的任务列表文件名', use: '任务目录对象键。' },
  { name: 'NADOU_W3_TASKS_LATEST_KEY', def: '导出目录下的最新状态文件名', use: '任务状态补丁。' },
  { name: 'NADOU_W3_MANIFEST_KEY', def: '导出目录下的清单文件名', use: '对照表缺失时的退路，不作为主路径。' },
  { name: 'NADOU_W3_COPY_FRAMES', def: '0', use: '是否把截图拷进目标桶。默认关闭。' },
  { name: 'NADOU_V3_COS_SECRET_ID', def: '空', use: '目标桶凭证。配齐后成为读图第一级。' },
  { name: 'NADOU_V3_COS_SECRET_KEY', def: '空', use: '目标桶凭证。' },
  { name: 'NADOU_V3_COS_BUCKET', def: '空', use: '目标桶名。禁止写入页面和文档。' },
  { name: 'NADOU_V3_COS_REGION', def: '空', use: '目标桶地域。' },
  { name: 'NADOU_V3_LOCAL_STORAGE_DIR', def: '本机临时目录', use: '未配目标桶时的本地存储。' },
  { name: 'NADOU_BACKUP_COS_SECRET_ID', def: '空', use: '只能写备份前缀的凭证。' },
  { name: 'NADOU_BACKUP_COS_SECRET_KEY', def: '空', use: '备份凭证。' },
  { name: 'NADOU_BACKUP_COS_BUCKET', def: '空', use: '备份桶名。禁止抄写。' },
  { name: 'NADOU_BACKUP_COS_REGION', def: '空', use: '备份桶地域。' },
  { name: 'NADOU_BACKUP_COS_PREFIX', def: 'db-backup', use: '备份对象的逻辑前缀。' },
  { name: 'NADOU_RECOGNIZE_BASE_URL', def: '空', use: '片单识别服务地址。空则图片和 PDF 识别关闭。' },
  { name: 'NADOU_RECOGNIZE_HMAC_SECRET', def: '空', use: '识别服务签名。页面只显示已接入 / 未接入。' },
  { name: 'NADOU_DINGTALK_WEBHOOK_URL', def: '空', use: '失败告警。禁止把地址写进仓库、页面或日志。' },
  { name: 'NADOU_DINGTALK_WEBHOOK_SECRET', def: '空', use: '告警签名。' },
  { name: 'NADOU_BIZ_NOTIFY_ENABLED', def: '关', use: '订单群通知总开关。默认关闭。' },
  { name: 'NADOU_BIZ_DINGTALK_WEBHOOK_URL', def: '空', use: '订单群机器人。不要复用失败告警。地址只留在环境里。' },
  { name: 'NADOU_BIZ_DINGTALK_WEBHOOK_SECRET', def: '空', use: '订单群机器人签名。' },
  { name: 'NADOU_DINGTALK_APP_KEY', def: '空', use: '待办用的企业内部应用 Key。空则只跳过待办。' },
  { name: 'NADOU_DINGTALK_APP_SECRET', def: '空', use: '待办用的企业内部应用 Secret。只留在环境里。' },
  { name: 'NADOU_DINGTALK_TODO_EXECUTOR_UNIONIDS', def: '空', use: '待办执行人 unionId，逗号分隔。多人同时指派。不要写进页面。' },
  { name: 'NADOU_DINGTALK_TODO_CREATOR_UNIONID', def: '空', use: '待办创建人。必填，且不能是执行人。钉钉不提醒创建人。空则跳过待办。' },
  { name: 'NADOU_ADMIN_BASE_URL', def: '空', use: '后台站点来源，不写路径、不写真实域名。待办详情打开订单列表。空则仍创建、不带链接。' },
  { name: 'DATABASE_URL', def: '不抄写', use: '数据库连接串。只存在于环境，恢复演练用单独的新库变量。' },
];
const commands = `# 手动增量同步（默认不拷截图）。--full 会把本批快照里没有的记录标为下架，不删除。
python -m nadou v3-w3-import
python -m nadou v3-w3-import --source DIR
python -m nadou v3-w3-import --full

# 补空截图：只填 source_frame_key，不覆盖已有、不拷贝文件。先 dry-run。
python -m nadou v3-fill-empty-frames --dry-run
python -m nadou v3-fill-empty-frames --source DIR --batch-size 5000

# 改写老帧路径：只改 source_frame_key。先备份，再 dry-run，正式跑留下日志。目标不存在的行不动。
python -m nadou v3-w3-import --rewrite-frame-paths --dry-run
python -m nadou v3-w3-import --rewrite-frame-paths --limit 1000 --log rewrite-stage.jsonl
python -m nadou v3-w3-import --rollback-frame-paths --log rewrite-stage.jsonl

# 存量扫描：只把 ok 标成 pending。范围 kangxi / single-char / all。先 dry-run。
python -m nadou v3-scan-suspect --dry-run --scope all
python -m nadou v3-scan-suspect --scope all --batch-size 500

# Qwen 复核。dry-run 只打印判定，不写库。正式跑先加 --limit。
python -m nadou v3-auto-verify --dry-run --limit 20
python -m nadou v3-auto-verify --limit 50 --concurrency 4
python -m nadou v3-auto-verify --program 示例短名 --dry-run

# 其余只读先行，--apply 才落库。
python -m nadou v3-recognize-cleanup
python -m nadou v3-evidence-timeout
python -m nadou query-retention

# 订单钉钉通知。在部署目录执行，和定时任务同一条容器命令。
# drain 每分钟跑，daily 每天 09:00（北京时间）写昨日汇总再发送。
docker compose -p nadou -f compose.prod.yml --env-file .env.prod run --rm --no-deps -T --entrypoint python api -m nadou v3-biz-notify drain
docker compose -p nadou -f compose.prod.yml --env-file .env.prod run --rm --no-deps -T --entrypoint python api -m nadou v3-biz-notify daily`;
const bans = [
  { ban: '连接或改写视频消消乐库', why: '检测方的库不是飞刀帮的库。只读导出文件，任何写入都会破坏对方数据。' },
  { ban: '直接删除生产在架表或整表清空', why: '订单、解锁和复核结论都挂在这些行上，导出文件补不回业务状态。' },
  { ban: '不备份就跑迁移或 --full', why: '全量重扫会把快照中已消失的记录标为下架。没有经过校验的备份就不能回退。' },
  { ban: '不备份、不 dry-run 就改写帧路径', why: '只改 source_frame_key，但打错库或没有 JSON 行日志就难以回滚。先备份，再 dry-run。' },
  { ban: '把密钥、桶名、连接串、告警地址写进页面、仓库或日志', why: '凭据一旦进了前端包或 git，就视为泄露。这里只允许变量名和已配置 / 未配置。' },
  { ban: '跳过 --dry-run 直接扫描、补路径或自动复核', why: '会把正常短名藏起来，或产生模型费用。dry-run 不代表已经落库。' },
  { ban: '为已经 404 的老截图反复拷贝或手改生产键', why: '已知 2 个老任务的对象已经不在三级存储里，重复任务只会制造失败。' },
  { ban: '把转储恢复进正在服务的库', why: '会覆盖线上数据。先恢复到新库，核对之后再单独做切换。' },
];
const troubles = [
  { sym: '数据未更新', look: '数据入库最近一批是不是失败；工作台的最近入库时间。', next: '看失败原因是缺文件、校验未过还是任务未完成。失败批不推进游标，修源之后重跑 v3-w3-import，不要先上 --full。' },
  { sym: '截图 404', look: '键是否仍以 OCR图片/ 开头；三级读取是否都没有对象。', next: '对象已在永久目录时，按手册第 8.4 节先备份再改键。已经删掉的 2 个老任务标成缺失即可，停止重试。帧 URL 打不开是预期，系统本来就不用它。' },
  { sym: '搜不到某节目', look: '在架查询按节目名搜，看状态是待复核、已下架、延迟公开还是待分类。', next: '待复核走撤销误判或等模型。已下架走恢复上架。维权延迟要等 publish_at。待分类要在数据入库里归类。片名先试试去掉空格和季数。' },
  { sym: '导入中断', look: '批次状态是否停在进行中或失败；排除原因里的待复核条数。', next: '分块已经提交的部分可以重跑，upsert 不会双份。不要在中断期间删表。整批成功后游标才前进。' },
  { sym: '自动复核没动静', look: '监控区 Key 是否已配置，今日已用是否顶到限额。', next: '没有定时器。先 --dry-run --limit，再小批量正式跑。未配置密钥会直接退出。' },
  { sym: '备份不可用', look: '本地是否有完整转储和校验文件；上传步骤是否报大小不一致。', next: '残文件不能当备份。在新库做 pg_restore 演练，不要指向当前服务库。' },
];
function scrollTo(id) {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
async function load(refresh) {
  loading.value = true;
  try { d.value = await call('/data-overview' + (refresh ? '?refresh=true' : '')); } catch (e) { MessagePlugin.error(e.message); } finally { loading.value = false; }
}
onMounted(() => load(false));
</script>
<style scoped>
.handbook { min-width: 0; }
.handbook h1 { font-size: 20px; line-height: 1.4; }
.toc { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 16px; position: sticky; top: 0; z-index: 5; padding: 8px 0; background: var(--td-bg-color-page); }
.toc button { color: var(--td-brand-color); background: var(--td-brand-color-light); border: 0; border-radius: 999px; padding: 4px 10px; font: inherit; font-size: 12px; line-height: 20px; cursor: pointer; }
.handbook section { scroll-margin-top: 48px; }
.grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; }
.metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); margin-bottom: 12px; }
.stat .label { color: var(--td-text-color-secondary); font-size: 13px; margin-bottom: 6px; }
.stat b { font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.stat .model { font-size: 16px; }
.nest { box-shadow: none; border: 1px solid var(--td-component-stroke); margin-bottom: 0; }
.handbook h3 { font-size: 14px; margin: 16px 0 8px; }
.handbook p, .formula { line-height: 1.75; }
.formula { margin: 8px 0; padding-left: 20px; }
.small { font-size: 12px; }
.table-wrap { max-width: 100%; overflow-x: auto; }
.sheet { width: 100%; border-collapse: collapse; font-size: 13px; min-width: 560px; }
.sheet th, .sheet td { border-bottom: 1px solid var(--td-component-stroke); padding: 8px 10px; text-align: left; vertical-align: top; line-height: 1.6; }
.sheet th { color: var(--td-text-color-secondary); font-weight: 600; white-space: nowrap; }
.sheet.danger { border-left: 3px solid var(--td-error-color); }
.flow-wrap { max-width: 100%; overflow-x: auto; }
.flow { display: flex; gap: 10px; list-style: none; padding: 0; margin: 0; min-width: 980px; }
.flow li { flex: 1 0 150px; border: 1px solid var(--td-component-stroke); border-radius: 8px; padding: 10px 12px; background: var(--td-bg-color-container); }
.flow .n { display: inline-flex; width: 20px; height: 20px; border-radius: 999px; align-items: center; justify-content: center; background: var(--td-brand-color-light); color: var(--td-brand-color); font-size: 12px; font-weight: 600; }
.flow b { display: block; margin: 6px 0; font-size: 13px; }
.flow .who, .flow p { margin: 0; color: var(--td-text-color-secondary); font-size: 12px; line-height: 1.6; }
.cmd { margin: 8px 0; padding: 12px; border-radius: 8px; background: var(--td-bg-color-secondarycontainer); overflow-x: auto; white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; line-height: 1.6; }
.cover-bar { width: 100%; max-width: 520px; }
@media (max-width: 1100px) {
  .grid.stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .grid.stats, .metrics { grid-template-columns: minmax(0, 1fr); }
  .sheet { min-width: 480px; }
  .stat .label { line-height: 1.4; }
}
</style>
