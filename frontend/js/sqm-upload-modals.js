(function () {
  'use strict';

  // [fix F-3] window.API 즉시캡처 제거 → fetch 시점에 실시간 읽기
  function _api() { return window.SQM_API_BASE || (window.location && window.location.origin) || ''; }
  // [FIX UNDEF-CALL] 의존 함수들을 즉시 캡처하지 않고 실행 시점에 window.* 참조
  function escapeHtml(s) { return (window.escapeHtml || function(x){ return String(x).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); })(s); }
  function showDataModal(t, h) { if (window.showDataModal) window.showDataModal(t, h); }
  function showToast(type, msg) { if (window.showToast) window.showToast(type, msg); }
  function dbgLog() { if (window.dbgLog) window.dbgLog.apply(window, arguments); }

  function currentRoute() {
    return typeof window.getCurrentRoute === 'function' ? window.getCurrentRoute() : null;
  }

  function renderAllocationValidation(v) {
    if (!v || !v.issues || !v.issues.length) return '';
    var level = v.level || 'ok';
    var color = level === 'error' ? 'var(--danger)' : (level === 'warning' ? 'var(--warning)' : 'var(--success,#22c55e)');
    var title = level === 'ok' ? 'Allocation 매칭 정상' : 'Allocation 매칭 확인 필요';
    var issues = v.issues || [];
    return '<details open style="margin-top:8px;border:1px solid ' + color + ';border-radius:6px;padding:8px 10px;background:var(--bg-hover)">'
      + '<summary style="cursor:pointer;font-weight:700;color:' + color + '">' + escapeHtml(title) + ' (' + issues.length + '건)</summary>'
      + '<ul style="margin:8px 0 0 18px;padding:0;font-size:.82rem;color:var(--text-muted)">'
      + issues.slice(0, 20).map(function(it) {
        return '<li>' + escapeHtml(it.message || it.code || '') + '</li>';
      }).join('')
      + '</ul></details>';
  }

  /* ===================================================
     8b. Excel 업로드 모달 — Phase 4-B 공통 유틸
     (수동 입고 / 반품 입고 공용 — endpoint + title 만 다름)
     =================================================== */
  function _showExcelUploadModal(opts) {
    // opts: { title, subtitle, endpoint, onSuccess(data), columnsHint }
    var html = [
      '<div style="max-width:640px">',
      '  <h2 style="margin:0 0 12px 0">' + escapeHtml(opts.title) + '</h2>',
      '  <p style="color:var(--text-muted);margin:0 0 16px 0;font-size:.9rem">',
      '    ' + opts.subtitle,
      '  </p>',
      '  <div id="xls-drop-zone" style="border:2px dashed var(--border);border-radius:8px;padding:32px 16px;text-align:center;background:var(--bg-hover);cursor:pointer;margin-bottom:16px">',
      '    <div style="font-size:2.5rem;margin-bottom:8px">📁</div>',
      '    <div id="xls-file-name" style="color:var(--text-muted)">클릭 또는 파일을 여기에 드롭하세요</div>',
      '  </div>',
      '  <input type="file" id="xls-file-input" accept=".xlsx,.xls" style="display:none">',
      '  <div id="xls-progress" style="display:none;margin-bottom:16px">',
      '    <div style="background:var(--bg-hover);border-radius:4px;height:8px;overflow:hidden">',
      '      <div id="xls-progress-bar" style="background:var(--accent);height:100%;width:0%;transition:width .3s"></div>',
      '    </div>',
      '    <div id="xls-progress-text" style="font-size:.85rem;color:var(--text-muted);margin-top:4px">준비 중...</div>',
      '  </div>',
      '  <div id="xls-result" style="margin-bottom:16px"></div>',
      '  <div style="display:flex;gap:8px;justify-content:flex-end">',
      '    <button id="xls-cancel-btn" class="btn btn-ghost">닫기</button>',
      '    <button id="xls-upload-btn" class="btn btn-primary" disabled>업로드</button>',
      '  </div>',
      '</div>'
    ].join('\n');

    showDataModal('', html);

    var fileInput = document.getElementById('xls-file-input');
    var dropZone  = document.getElementById('xls-drop-zone');
    var fileName  = document.getElementById('xls-file-name');
    var uploadBtn = document.getElementById('xls-upload-btn');
    var cancelBtn = document.getElementById('xls-cancel-btn');
    var progress  = document.getElementById('xls-progress');
    var progressBar = document.getElementById('xls-progress-bar');
    var progressText = document.getElementById('xls-progress-text');
    var resultBox = document.getElementById('xls-result');
    var selectedFile = null;

    function setFile(f) {
      if (!f) return;
      if (!/\.(xlsx|xls)$/i.test(f.name)) {
        showToast('error', 'Excel 파일(.xlsx/.xls)만 가능합니다: ' + f.name);
        return;
      }
      selectedFile = f;
      fileName.innerHTML = '✅ <strong>' + escapeHtml(f.name) + '</strong> (' + Math.round(f.size/1024) + ' KB)';
      uploadBtn.disabled = false;
    }

    dropZone.addEventListener('click', function(){ fileInput.click(); });
    fileInput.addEventListener('change', function(e){
      if (e.target.files && e.target.files[0]) setFile(e.target.files[0]);
    });
    dropZone.addEventListener('dragover', function(e){ e.preventDefault(); dropZone.style.background='var(--bg-active)'; });
    dropZone.addEventListener('dragleave', function(){ dropZone.style.background='var(--bg-hover)'; });
    dropZone.addEventListener('drop', function(e){
      e.preventDefault();
      dropZone.style.background='var(--bg-hover)';
      if (e.dataTransfer.files && e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]);
    });
    cancelBtn.addEventListener('click', function(){
      var modal = document.getElementById('sqm-modal'); if (modal) modal.style.display = 'none';
    });

    uploadBtn.addEventListener('click', function(){
      if (!selectedFile) return;
      uploadBtn.disabled = true;
      cancelBtn.disabled = true;
      progress.style.display = 'block';
      progressBar.style.width = '10%';
      progressText.textContent = '업로드 중...';
      resultBox.innerHTML = '';

      var form = new FormData();
      form.append('file', selectedFile, selectedFile.name);

      var xhr = new XMLHttpRequest();
      xhr.open('POST', _api() + opts.endpoint);
      xhr.upload.onprogress = function(e){
        if (e.lengthComputable) {
          var pct = Math.round((e.loaded / e.total) * 70) + 10;
          progressBar.style.width = pct + '%';
          progressText.textContent = '업로드 중... ' + pct + '%';
        }
      };
      xhr.onload = function(){
        progressBar.style.width = '100%';
        cancelBtn.disabled = false;
        var body;
        try { body = JSON.parse(xhr.responseText); } catch(e){ body = null; }
        if (xhr.status >= 200 && xhr.status < 300 && body && body.ok) {
          progressText.textContent = body.message || '완료';
          var extraHtml = opts.onSuccess ? opts.onSuccess(body.data || {}) : '';
          resultBox.innerHTML =
            '<div style="padding:12px;background:var(--bg-hover);border-radius:6px;border-left:4px solid var(--success)">' +
            '<div style="font-weight:600;margin-bottom:4px">✅ ' + escapeHtml(body.message||'완료') + '</div>' +
            (extraHtml || '') +
            '</div>';
          showToast('success', body.message || '완료');
          dbgLog('🟢','XLS-UPLOAD OK', opts.endpoint + ' — ' + (body.message||''), '#66bb6a');
          if (currentRoute() === 'inventory' && typeof window.loadInventoryPage === 'function') window.loadInventoryPage();
          if (typeof window.loadKpi === 'function') window.loadKpi();
        } else {
          var errMsg = (body && (body.detail || body.error || body.message)) || ('HTTP ' + xhr.status);
          if (typeof errMsg === 'object') errMsg = JSON.stringify(errMsg);
          progressText.textContent = '실패';
          progressBar.style.background = 'var(--danger)';
          var errExtra = '';
          if (body && body.data && body.data.errors) {
            errExtra = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ 실패 상세</summary><pre style="white-space:pre-wrap;font-size:.85rem;margin-top:8px">' +
              escapeHtml(JSON.stringify(body.data.errors, null, 2)) + '</pre></details>';
          }
          resultBox.innerHTML =
            '<div style="padding:12px;background:var(--bg-hover);border-radius:6px;border-left:4px solid var(--danger)">' +
            '<div style="font-weight:600">❌ 업로드 실패</div>' +
            '<div style="color:var(--text-muted);font-size:.85rem;margin-top:4px">' + escapeHtml(String(errMsg)) + '</div>' +
            errExtra +
            '</div>';
          showToast('error', '실패: ' + errMsg);
          dbgLog('🔴','XLS-UPLOAD FAIL', opts.endpoint + ' — ' + String(errMsg), '#ef5350');
          uploadBtn.disabled = false;
        }
      };
      xhr.onerror = function(){
        progressText.textContent = '네트워크 에러';
        progressBar.style.background = 'var(--danger)';
        resultBox.innerHTML = '<div style="padding:12px;color:var(--danger)">네트워크 에러 — API 서버를 확인하세요</div>';
        showToast('error', '네트워크 에러');
        uploadBtn.disabled = false;
        cancelBtn.disabled = false;
      };
      xhr.send(form);
    });
  }

  /* 수동 입고 (F002) */
  function showInboundManualUploadModal() {
    _showExcelUploadModal({
      title: '📊 수동 입고 — Excel 업로드',
      subtitle: '엑셀 파일(.xlsx/.xls)을 선택하세요. 컬럼: <code>lot_no, sap_no, bl_no, container_no, product, net_weight, stock_date</code> 등',
      endpoint: '/api/inbound/bulk-import-excel',
      onSuccess: function(d) {
        var errHtml = '';
        if (d.errors && d.errors.length) {
          errHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ ' + d.errors.length + '건 실패 상세</summary><table class="data-table" style="margin-top:8px;font-size:.85rem"><thead><tr><th>행</th><th>LOT</th><th>사유</th></tr></thead><tbody>' +
            d.errors.map(function(er){
              return '<tr><td>'+er.row+'</td><td>'+escapeHtml(er.lot_no||'-')+'</td><td>'+escapeHtml(er.reason||'')+'</td></tr>';
            }).join('') + '</tbody></table></details>';
        }
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · 성공 ' + (d.success_count||0) + ' / 실패 ' + (d.fail_count||0) + ' / 총 ' + (d.total||0) +
               ' · 매핑: ' + ((d.matched_columns||[]).join(', ')) + '</div>' + errHtml;
      }
    });
  }
  window.showInboundManualUploadModal = showInboundManualUploadModal;

  /* 반품 입고 (F007) */
  function showReturnInboundUploadModal() {
    _showExcelUploadModal({
      title: '🔄 반품 입고 — Excel 업로드',
      subtitle: '반품 Excel 파일을 선택하세요. 기존 PICKING 데이터와 자동 매칭되어 재고로 복구됩니다.',
      endpoint: '/api/inbound/return-excel',
      onSuccess: function(d) {
        var detailHtml = '';
        if (d.details && d.details.length) {
          detailHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--text-muted)">📋 처리 상세 (' + d.details.length + '건)</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px;max-height:240px;overflow:auto">' +
            escapeHtml(JSON.stringify(d.details.slice(0,50), null, 2)) + '</pre></details>';
        }
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · <strong style="color:var(--accent)">' + (d.returned||0) + '건</strong> 반품 복구</div>' + detailHtml;
      }
    });
  }
  window.showReturnInboundUploadModal = showReturnInboundUploadModal;

  /* Allocation 입력 (F014) — 출고 예약 Excel 업로드 */
  function showAllocationUploadModal() {
    _showExcelUploadModal({
      title: '📍 Allocation 입력 — Excel 업로드',
      subtitle: 'Allocation Excel 파일을 선택하세요. 컬럼: <code>lot_no, sold_to, sale_ref, qty_mt, outbound_date, sublot_count</code>',
      endpoint: '/api/allocation/bulk-import-excel',
      onSuccess: function(d) {
        // ── validation_summary 경고 배너 ──────────────────
        var vs = d.validation_summary || {};
        var vsHtml = '';
        var vsItems = [];
        if (vs.skipped_no_lot > 0)
          vsItems.push('LOT NO 없음: <b>' + vs.skipped_no_lot + '행</b> 건너뜀');
        if (vs.warn_no_qty && vs.warn_no_qty.length)
          vsItems.push('QTY(MT) 0 이하: <b>' + vs.warn_no_qty.length + '건</b> (' + vs.warn_no_qty.slice(0,5).join(', ') + (vs.warn_no_qty.length>5?'…':'') + ')');
        if (vs.warn_no_sold_to && vs.warn_no_sold_to.length)
          vsItems.push('SOLD TO 없음: <b>' + vs.warn_no_sold_to.length + '건</b> (' + vs.warn_no_sold_to.slice(0,5).join(', ') + (vs.warn_no_sold_to.length>5?'…':'') + ')');
        if (vsItems.length) {
          vsHtml = '<div style="background:rgba(255,193,7,.1);border:1px solid #ffc107;border-radius:6px;padding:8px 12px;margin-top:8px;font-size:.83rem">' +
            '<b style="color:#ffc107">⚠️ 데이터 검증 알림</b><br>' +
            vsItems.map(function(s){ return '&nbsp;• ' + s; }).join('<br>') +
            '<br><span style="color:var(--text-muted);font-size:.79rem">예약은 완료됐습니다. 위 항목은 실무 확인이 필요합니다.</span>' +
            '</div>';
        }
        // ── 기존 에러/경고 ─────────────────────────────────
        var warnHtml = '';
        if (d.errors && d.errors.length) {
          warnHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ 경고 ' + d.errors.length + '건</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px;max-height:200px;overflow:auto">' +
            escapeHtml(d.errors.join('\n')) + '</pre></details>';
        }
        var detailHtml = '';
        if (d.error_details && d.error_details.length) {
          detailHtml = '<details style="margin-top:4px"><summary style="cursor:pointer;color:var(--text-muted)">상세 (' + d.error_details.length + '건)</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px;max-height:200px;overflow:auto">' +
            escapeHtml(JSON.stringify(d.error_details, null, 2)) + '</pre></details>';
        }
        var aiBadge = d.mapping_source === 'AI폴백'
          ? ' <span style="background:#7c3aed;color:#fff;font-size:.75rem;padding:1px 6px;border-radius:10px">🤖 AI 매핑</span>'
          : '';
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · <strong style="color:var(--accent)">' + (d.reserved||0) + '건</strong> 예약 / 총 ' + (d.total_rows||0) + '행' + aiBadge + ' · 매핑: ' + ((d.matched_columns||[]).join(', ')) +
               '</div>' + vsHtml + warnHtml + detailHtml;
      }
    });
  }
  window.showAllocationUploadModal = showAllocationUploadModal;

  function showTonbagLocationUploadModal() {
    _showExcelUploadModal({
      title: '📍 톤백 위치 매핑 — Excel 업로드',
      subtitle: 'Excel 컬럼: <code>lot_no, sub_lt, location, reason(선택), note(선택)</code>',
      endpoint: '/api/tonbag/location-upload',
      onSuccess: function(d) {
        var errHtml = '';
        if (d.errors && d.errors.length) {
          errHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ ' + d.errors.length + '건 실패 상세</summary><table class="data-table" style="margin-top:8px;font-size:.85rem"><thead><tr><th>행</th><th>LOT</th><th>sub_lt</th><th>사유</th></tr></thead><tbody>' +
            d.errors.map(function(er){
              return '<tr><td>'+er.row+'</td><td>'+escapeHtml(er.lot_no||'-')+'</td><td>'+(er.sub_lt||'-')+'</td><td>'+escapeHtml(er.reason||'')+'</td></tr>';
            }).join('') + '</tbody></table></details>';
        }
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · 성공 <strong style="color:var(--accent)">' + (d.success_count||0) + '건</strong> / 실패 ' + (d.fail_count||0) +
               ' / 총 ' + (d.total||0) + '</div>' + errHtml;
      }
    });
  }
  window.showTonbagLocationUploadModal = showTonbagLocationUploadModal;

  function _showPdfUploadModal(opts) {
    // opts: {title, subtitle, endpoint, onSuccess(data) → HTML}
    var html = [
      '<div style="max-width:640px">',
      '  <h2 style="margin:0 0 12px 0">' + escapeHtml(opts.title) + '</h2>',
      '  <p style="color:var(--text-muted);margin:0 0 16px 0;font-size:.9rem">',
      '    ' + opts.subtitle,
      '  </p>',
      '  <div id="pdf-drop2-zone" style="border:2px dashed var(--border);border-radius:8px;padding:32px 16px;text-align:center;background:var(--bg-hover);cursor:pointer;margin-bottom:16px">',
      '    <div style="font-size:2.5rem;margin-bottom:8px">📄</div>',
      '    <div id="pdf-drop2-name" style="color:var(--text-muted)">클릭 또는 PDF 파일을 여기에 드롭하세요</div>',
      '  </div>',
      '  <input type="file" id="pdf-drop2-input" accept=".pdf" style="display:none">',
      '  <div id="pdf-drop2-progress" style="display:none;margin-bottom:16px">',
      '    <div style="background:var(--bg-hover);border-radius:4px;height:8px;overflow:hidden">',
      '      <div id="pdf-drop2-bar" style="background:var(--accent);height:100%;width:0%;transition:width .3s"></div>',
      '    </div>',
      '    <div id="pdf-drop2-text" style="font-size:.85rem;color:var(--text-muted);margin-top:4px">준비 중...</div>',
      '  </div>',
      '  <div id="pdf-drop2-result" style="margin-bottom:16px"></div>',
      '  <div style="display:flex;gap:8px;justify-content:flex-end">',
      '    <button id="pdf-drop2-cancel" class="btn btn-ghost">닫기</button>',
      '    <button id="pdf-drop2-upload" class="btn btn-primary" disabled>업로드</button>',
      '  </div>',
      '</div>'
    ].join('\n');
    showDataModal('', html);

    var dz = document.getElementById('pdf-drop2-zone');
    var fi = document.getElementById('pdf-drop2-input');
    var nm = document.getElementById('pdf-drop2-name');
    var ub = document.getElementById('pdf-drop2-upload');
    var cb = document.getElementById('pdf-drop2-cancel');
    var pg = document.getElementById('pdf-drop2-progress');
    var bar = document.getElementById('pdf-drop2-bar');
    var tx = document.getElementById('pdf-drop2-text');
    var rb = document.getElementById('pdf-drop2-result');
    var f = null;

    function setFile(x) {
      if (!x) return;
      if (!/\.pdf$/i.test(x.name)) { showToast('error', 'PDF 파일만 가능: ' + x.name); return; }
      f = x;
      nm.innerHTML = '✅ <strong>' + escapeHtml(x.name) + '</strong> (' + Math.round(x.size/1024) + ' KB)';
      ub.disabled = false;
    }
    dz.addEventListener('click', function(){ fi.click(); });
    fi.addEventListener('change', function(e){ if (e.target.files && e.target.files[0]) setFile(e.target.files[0]); });
    dz.addEventListener('dragover', function(e){ e.preventDefault(); dz.style.background='var(--bg-active)'; });
    dz.addEventListener('dragleave', function(){ dz.style.background='var(--bg-hover)'; });
    dz.addEventListener('drop', function(e){ e.preventDefault(); dz.style.background='var(--bg-hover)'; if (e.dataTransfer.files && e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); });
    cb.addEventListener('click', function(){ var modal = document.getElementById('sqm-modal'); if (modal) modal.style.display='none'; });

    ub.addEventListener('click', function(){
      if (!f) return;
      ub.disabled = true; cb.disabled = true;
      pg.style.display = 'block'; bar.style.width = '10%'; tx.textContent = '업로드 중...';
      rb.innerHTML = '';

      var form = new FormData();
      form.append('file', f, f.name);
      var xhr = new XMLHttpRequest();
      xhr.open('POST', _api() + opts.endpoint);
      xhr.upload.onprogress = function(e){
        if (e.lengthComputable) {
          var pct = Math.round((e.loaded/e.total)*70)+10;
          bar.style.width = pct+'%'; tx.textContent = '업로드 중... '+pct+'%';
        }
      };
      xhr.onload = function(){
        bar.style.width='100%'; cb.disabled = false;
        var body; try { body = JSON.parse(xhr.responseText); } catch(e){ body = null; }
        if (xhr.status >= 200 && xhr.status < 300 && body && body.ok) {
          tx.textContent = body.message || '완료';
          var extra = opts.onSuccess ? opts.onSuccess(body.data||{}) : '';
          rb.innerHTML = '<div style="padding:12px;background:var(--bg-hover);border-radius:6px;border-left:4px solid var(--success)"><div style="font-weight:600;margin-bottom:4px">✅ '+escapeHtml(body.message||'완료')+'</div>'+(extra||'')+'</div>';
          showToast('success', body.message || '완료');
          dbgLog('🟢','PDF-UPLOAD OK', opts.endpoint, '#66bb6a');
          if (currentRoute() === 'inventory' && typeof window.loadInventoryPage === 'function') window.loadInventoryPage();
          if (typeof window.loadKpi === 'function') window.loadKpi();
        } else {
          var errMsg = (body && (body.detail || body.error || body.message)) || ('HTTP '+xhr.status);
          if (typeof errMsg === 'object') errMsg = JSON.stringify(errMsg);
          tx.textContent = '실패'; bar.style.background = 'var(--danger)';
          var errExtra = '';
          if (body && body.data && body.data.errors) {
            errExtra = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ 상세</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px;max-height:240px;overflow:auto">'+escapeHtml(JSON.stringify(body.data.errors, null, 2))+'</pre></details>';
          }
          rb.innerHTML = '<div style="padding:12px;background:var(--bg-hover);border-radius:6px;border-left:4px solid var(--danger)"><div style="font-weight:600">❌ 실패</div><div style="color:var(--text-muted);font-size:.85rem;margin-top:4px">'+escapeHtml(String(errMsg))+'</div>'+errExtra+'</div>';
          showToast('error', '실패: '+errMsg);
          ub.disabled = false;
        }
      };
      xhr.onerror = function(){
        tx.textContent = '네트워크 에러'; bar.style.background = 'var(--danger)';
        rb.innerHTML = '<div style="padding:12px;color:var(--danger)">네트워크 에러</div>';
        showToast('error', '네트워크 에러');
        ub.disabled = false; cb.disabled = false;
      };
      xhr.send(form);
    });
  }

  /* F001 PDF 스캔 입고 (Packing List) — 레거시 단일 PDF 업로드 (Sprint 1-2 이후 showOneStopInboundModal로 대체) */
  function showPdfInboundUploadModal() {
    _showPdfUploadModal({
      title: '📄 PDF 스캔 입고 (Packing List)',
      subtitle: 'Packing List PDF 파일을 선택하세요. 자동 파싱 후 재고에 등록합니다.',
      endpoint: '/api/inbound/pdf-upload',
      onSuccess: function(d) {
        var errHtml = '';
        if (d.errors && d.errors.length) {
          errHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ 실패 ' + d.errors.length + '건</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px;max-height:200px;overflow:auto">' + escapeHtml(JSON.stringify(d.errors, null, 2)) + '</pre></details>';
        }
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · Folio: ' + escapeHtml(d.folio||'-') +
               ' · 제품: ' + escapeHtml(d.product||'-') +
               ' · LOT 총 ' + (d.lots_total||0) + '개' +
               ' · <strong style="color:var(--accent)">저장 ' + (d.saved_count||0) + '건</strong>' +
               '</div>' + errHtml;
      }
    });
  }
  window.showPdfInboundUploadModal = showPdfInboundUploadModal;

  /* D/O PDF 업로드 */
  function showDoUploadModal() {
    _showPdfUploadModal({
      title: '📋 D/O PDF 업로드',
      subtitle: 'D/O PDF 파일을 선택하세요. 해당 LOT에 D/O 정보를 업데이트합니다.',
      endpoint: '/api/inbound/do',
      onSuccess: function(d) {
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: '
          + escapeHtml(d.filename||'-') + ' · LOT: ' + escapeHtml(d.lot_no||'-')
          + ' · <strong style="color:var(--accent)">D/O 등록 완료</strong></div>';
      }
    });
  }
  window.showDoUploadModal = showDoUploadModal;

  /* Sales Order Excel 업로드 */
  function showSalesOrderUploadModal() {
    _showExcelUploadModal({
      title: '📊 Sales Order Excel 업로드',
      subtitle: 'Sales Order Excel 파일(.xlsx/.xls)을 선택하세요.',
      endpoint: '/api/action2/sales-order-upload',
      onSuccess: function(d) {
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: '
          + escapeHtml(d.filename||'-') + ' · 처리 ' + (d.count||0) + '건</div>';
      }
    });
  }
  window.showSalesOrderUploadModal = showSalesOrderUploadModal;

  /* OneStop Inbound module -> sqm-onestop-inbound.js */
  /* F017 Picking List PDF 업로드 */
  function showPickingListPdfModal() {
    _showPdfUploadModal({
      title: '📋 Picking List PDF 업로드',
      subtitle: 'Picking List PDF 를 업로드하면 자동 파싱하여 picking_table 에 반영합니다.',
      endpoint: '/api/outbound/picking-list-pdf',
      onSuccess: function(d) {
        var warnHtml = '';
        if (d.warnings && d.warnings.length) {
          warnHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ 경고 ' + d.warnings.length + '건</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px">' + escapeHtml(d.warnings.join('\n')) + '</pre></details>';
        }
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · 방법: ' + escapeHtml(d.parse_method||'-') +
               ' · LOT ' + (d.total_lots||0) + '개 · 일반 ' + (d.total_normal_mt||0) + ' MT · 샘플 ' + (d.total_sample_kg||0) + ' KG' +
               ' · <strong style="color:var(--accent)">반영 ' + (d.applied||0) + '건</strong>' +
               '</div>' + renderAllocationValidation(d.allocation_validation) + warnHtml;
      }
    });
  }
  window.showPickingListPdfModal = showPickingListPdfModal;
  /* Picking List Excel 업로드 (피킹 이력 반영) */
  function showPickingListExcelModal() {
    _showExcelUploadModal({
      title: '📋 Picking List Excel 업로드',
      subtitle: 'Picking List Excel(.xlsx) 을 업로드하면 자동 파싱하여 picking_table 에 반영합니다.',
      endpoint: '/api/outbound/picking-import-excel',
      onSuccess: function(d) {
        var warnHtml = '';
        if (d.warnings && d.warnings.length) {
          warnHtml = '<details style="margin-top:8px"><summary style="cursor:pointer;color:var(--warning)">⚠️ 경고 ' + d.warnings.length + '건</summary><pre style="white-space:pre-wrap;font-size:.8rem;margin-top:8px">' + escapeHtml(d.warnings.join('\n')) + '</pre></details>';
        }
        return '<div style="color:var(--text-muted);font-size:.85rem">파일: ' + escapeHtml(d.filename||'-') +
               ' · 방법: ' + escapeHtml(d.parse_method||'-') +
               ' · LOT ' + (d.total_lots||0) + '개 · 일반 ' + (d.total_normal_mt||0) + ' MT · 샘플 ' + (d.total_sample_kg||0) + ' KG' +
               ' · <strong style="color:var(--accent)">반영 ' + (d.applied||0) + '건</strong>' +
               '</div>' + renderAllocationValidation(d.allocation_validation) + warnHtml;
      }
    });
  }
  window.showPickingListExcelModal = showPickingListExcelModal;

  /* ===================================================
     8p. 바코드 스캔 업로드 — CSV/Excel 파일 업로드
     =================================================== */
  function showBarcodeScanUploadModal() {
    _showExcelUploadModal({
      title: '📊 바코드 스캔 업로드',
      subtitle: '바코드 스캔 결과 파일(Excel/CSV)을 선택하세요. 스캔된 UID와 LOT를 매칭하여 출고 처리합니다.',
      endpoint: '/api/inbound/bulk-import-excel',
      onSuccess: function(d) {
        return '<div style="color:var(--text-muted);font-size:.85rem">처리 결과: 성공 ' + (d.success_count||0) + ' / 실패 ' + (d.fail_count||0) + '</div>';
      }
    });
  }
  window.showBarcodeScanUploadModal = showBarcodeScanUploadModal;

  /* ═══════════════════════════════════════════════════════════════
     v8.7.0 (2026-05-25): 바코드 스캔 → SOLD 확정 모달
     2단계: dry_run preview → 사용자 확인 → 실제 적용
     ═══════════════════════════════════════════════════════════════ */
  function showBarcodeSoldConfirmModal() {
    // v8.7.0 fix: 메뉴바 자동 닫기 (onclick으로 호출되면 closeAllMenus 미호출되는 문제)
    try { if (window.closeAllMenus) window.closeAllMenus(); } catch (_e) {}
    var overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99998;display:flex;align-items:center;justify-content:center;';
    var box = document.createElement('div');
    box.style.cssText = 'background:var(--panel,#1e293b);border:1px solid var(--panel-border,#334155);border-radius:10px;padding:24px;width:680px;max-width:90vw;max-height:88vh;overflow-y:auto;color:var(--text,#e2e8f0);box-shadow:0 16px 50px rgba(0,0,0,0.5);';
    box.innerHTML =
      '<h2 style="margin:0 0 8px 0;font-size:18px;display:flex;align-items:center;gap:8px">' +
      '<span>📦</span> 바코드 스캔 → SOLD 확정' +
      '<span style="background:#ef4444;color:#fff;font-size:11px;padding:2px 8px;border-radius:4px;margin-left:auto">취소 불가 (final)</span>' +
      '</h2>' +
      '<p style="color:var(--text-muted,#94a3b8);font-size:13px;margin:0 0 16px 0">' +
      '현장에서 출고 시 톤백 바코드를 스캔한 Excel(.xlsx) 파일을 업로드하면 매칭된 톤백을 PICKED → SOLD 로 확정합니다.' +
      '<br>먼저 미리보기로 매칭 결과를 확인한 후 SOLD 확정을 진행하세요.' +
      '</p>' +
      '<div style="border:2px dashed var(--panel-border,#334155);border-radius:8px;padding:20px;text-align:center;margin-bottom:12px" id="bcs-dropzone">' +
      '<input type="file" id="bcs-file" accept=".xlsx,.xls" style="display:none">' +
      '<button id="bcs-pick" class="btn btn-primary" style="padding:8px 20px">📁 Excel 파일 선택</button>' +
      '<div id="bcs-fname" style="margin-top:10px;font-size:13px;color:var(--text-muted,#94a3b8)">선택된 파일 없음</div>' +
      '</div>' +
      '<div id="bcs-result" style="display:none;background:var(--bg,#0f172a);border:1px solid var(--panel-border,#334155);border-radius:6px;padding:14px;font-size:13px;margin-bottom:12px"></div>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end">' +
      '<button id="bcs-close" class="btn">닫기</button>' +
      '<button id="bcs-preview" class="btn btn-primary" disabled>🔍 미리보기 (dry_run)</button>' +
      '<button id="bcs-apply" class="btn" style="display:none;background:#ef4444;color:#fff;font-weight:700">✅ SOLD 확정 진행</button>' +
      '</div>';
    overlay.appendChild(box);
    document.body.appendChild(overlay);

    var fileInput = box.querySelector('#bcs-file');
    var fname     = box.querySelector('#bcs-fname');
    var resultEl  = box.querySelector('#bcs-result');
    var btnPick   = box.querySelector('#bcs-pick');
    var btnClose  = box.querySelector('#bcs-close');
    var btnPrev   = box.querySelector('#bcs-preview');
    var btnApply  = box.querySelector('#bcs-apply');

    btnPick.onclick = function() { fileInput.click(); };
    fileInput.onchange = function() {
      if (fileInput.files && fileInput.files[0]) {
        fname.textContent = '📄 ' + fileInput.files[0].name + ' (' + (fileInput.files[0].size/1024).toFixed(1) + ' KB)';
        btnPrev.disabled = false;
        btnApply.style.display = 'none';
        resultEl.style.display = 'none';
      }
    };
    btnClose.onclick = function() { document.body.removeChild(overlay); };

    function _renderResult(d, isPreview) {
      var s = d.summary || {};
      var matched = (d.preview && d.preview.matched) || [];
      var mismatch = (d.preview && d.preview.mismatch_status) || [];
      var notFound = (d.preview && d.preview.not_found) || [];
      var locChanged = matched.filter(function(m){ return m.location_changed; }).length;

      var html = '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px">' +
        '<div style="padding:8px;background:rgba(34,197,94,0.1);border:1px solid #22c55e44;border-radius:4px;text-align:center"><div style="color:#22c55e;font-weight:800;font-size:18px">' + (s.match||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">매칭 OK</div></div>' +
        '<div style="padding:8px;background:rgba(245,158,11,0.1);border:1px solid #f59e0b44;border-radius:4px;text-align:center"><div style="color:#f59e0b;font-weight:800;font-size:18px">' + (s.mismatch_status||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">중복 스킵<br>(이미 SOLD)</div></div>' +
        '<div style="padding:8px;background:rgba(239,68,68,0.1);border:1px solid #ef444444;border-radius:4px;text-align:center"><div style="color:#ef4444;font-weight:800;font-size:18px">' + (s.not_found||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">DB에 없음</div></div>' +
        '<div style="padding:8px;background:rgba(59,130,246,0.1);border:1px solid #3b82f644;border-radius:4px;text-align:center"><div style="color:#3b82f6;font-weight:800;font-size:18px">' + (s.total||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">총 행</div></div>' +
        '</div>';
      if (locChanged > 0) {
        html += '<div style="background:rgba(245,158,11,0.15);border-left:3px solid #f59e0b;padding:6px 10px;margin-bottom:8px;font-size:12px">📍 위치 변경 예정: <strong>' + locChanged + '</strong>건 (직원이 스캔한 실제 위치로 갱신)</div>';
      }
      // v8.7.0: 이전 상태 분포 표시 (어떤 상태에서 SOLD로 전환되는지)
      if (matched.length > 0) {
        var prevDist = {};
        matched.forEach(function(m){ var ps = m.previous_status || '?'; prevDist[ps] = (prevDist[ps]||0)+1; });
        var distStr = Object.keys(prevDist).map(function(k){ return k + ' ' + prevDist[k] + '건'; }).join(' · ');
        html += '<div style="background:rgba(34,197,94,0.1);border-left:3px solid #22c55e;padding:6px 10px;margin-bottom:8px;font-size:12px">🔄 상태 전환: ' + distStr + ' → <strong>SOLD</strong></div>';
      }
      if (!isPreview && s.applied != null) {
        html += '<div style="background:rgba(34,197,94,0.15);border-left:3px solid #22c55e;padding:8px 10px;margin-bottom:8px;font-weight:700;font-size:14px">✅ SOLD 확정 완료: <strong>' + s.applied + '</strong>건</div>';
      }
      function _list(title, rows, color, fmtFn) {
        if (!rows.length) return '';
        var inner = rows.slice(0, 10).map(fmtFn).join('');
        var more = rows.length > 10 ? '<div style="font-size:11px;color:var(--text-muted,#94a3b8);padding:4px 8px">... 외 ' + (rows.length - 10) + '건</div>' : '';
        return '<details style="margin-top:6px"><summary style="cursor:pointer;color:' + color + ';font-weight:600">' + title + ' (' + rows.length + ')</summary>' +
               '<div style="font-family:monospace;font-size:11px;max-height:140px;overflow-y:auto;background:rgba(0,0,0,0.2);padding:6px;border-radius:4px;margin-top:4px">' + inner + more + '</div></details>';
      }
      html += _list('⏸️ 중복 스킵 (이미 SOLD 처리됨)', mismatch, '#f59e0b', function(it){
        var note = it.note ? ' · ' + it.note : '';
        return '<div>' + escapeHtml(it.tonbag_uid||'-') + ' · 현재: ' + escapeHtml(it.current_status||'?') + ' · 위치: ' + escapeHtml(it.actual_location||'-') + escapeHtml(note) + '</div>';
      });
      html += _list('❌ DB에 없는 톤백 (처리 안 됨)', notFound, '#ef4444', function(it){
        return '<div>' + escapeHtml(it.tonbag_uid||'-') + ' · LOT: ' + escapeHtml(it.lot_no||'-') + ' · SubLT: ' + escapeHtml(it.sub_lt||'-') + '</div>';
      });
      if (d.warnings && d.warnings.length) {
        html += _list('🟡 파싱 경고', d.warnings.map(function(w){return {w:w};}), '#94a3b8', function(it){ return '<div>' + escapeHtml(it.w) + '</div>'; });
      }
      return html;
    }

    function _upload(dryRun, onDone) {
      if (!fileInput.files || !fileInput.files[0]) return;
      var fd = new FormData();
      fd.append('file', fileInput.files[0]);
      resultEl.style.display = 'block';
      resultEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-muted,#94a3b8)">⏳ ' + (dryRun ? '미리보기' : 'SOLD 확정') + ' 중...</div>';
      btnPrev.disabled = true;
      btnApply.disabled = true;
      fetch('/api/outbound/barcode-confirm-sold?dry_run=' + (dryRun ? 'true' : 'false'), {
        method: 'POST', body: fd
      }).then(function(r){ return r.json(); }).then(function(d){
        resultEl.innerHTML = _renderResult(d, dryRun);
        btnPrev.disabled = false;
        btnApply.disabled = false;
        if (onDone) onDone(d);
      }).catch(function(e){
        resultEl.innerHTML = '<div style="color:#ef4444;font-weight:700">❌ 실패: ' + escapeHtml(e.message||String(e)) + '</div>';
        btnPrev.disabled = false;
      });
    }

    btnPrev.onclick = function() {
      _upload(true, function(d) {
        var s = d.summary || {};
        if ((s.match||0) > 0) {
          btnApply.style.display = '';
          btnApply.textContent = '✅ SOLD 확정 진행 (' + s.match + '건)';
        }
      });
    };
    btnApply.onclick = async function() {
      if (!await window.sqmConfirmAsync('정말 ' + (btnApply.textContent.match(/\d+/) || [0]) + '건을 SOLD 로 확정하시겠습니까?\n\n⚠️ SOLD 는 취소할 수 없습니다 (차량 출발 = 거래 종료).')) return;
      _upload(false, function(d) {
        btnApply.style.display = 'none';
        btnPrev.disabled = true;
        // v8.7.0 fix Issue 3: SOLD 확정 후 관련 페이지 자동 새로고침
        // (현재 활성 페이지가 picked/outbound면 즉시 다시 로드 → SOLD된 톤백 사라짐)
        try {
          var route = window.getCurrentRoute && window.getCurrentRoute();
          if (route === 'picked' && window.loadPickedPage)      { window.loadPickedPage(); }
          else if (route === 'outbound' && window.loadOutboundPage) { window.loadOutboundPage(); }
          else if (route === 'inventory' && window.loadInventoryPage) { window.loadInventoryPage(); }
          else if (route === 'available' && window.loadAvailablePage) { window.loadAvailablePage(); }
          else if (route === 'allocation' && window.loadAllocationPage) { window.loadAllocationPage(); }
        } catch (_e) {}
        // 사이드바 뱃지(카운트)도 갱신
        try { if (window.refreshSidebarBadges) window.refreshSidebarBadges(); } catch (_e) {}
      });
    };
  }
  window.showBarcodeSoldConfirmModal = showBarcodeSoldConfirmModal;

  /* ═══════════════════════════════════════════════════════════════
     v8.7.0 (2026-05-25): 피킹리스트 기반 샘플 SOLD 확정 모달
     본품은 바코드로 확인하지만 샘플은 바코드 안 찍히므로
     피킹리스트(PDF/Excel) 파일에 명시된 샘플 행만 추출하여 SOLD 처리.
     ═══════════════════════════════════════════════════════════════ */
  function showPickingSampleSoldModal() {
    try { if (window.closeAllMenus) window.closeAllMenus(); } catch (_e) {}
    var overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99998;display:flex;align-items:center;justify-content:center;';
    var box = document.createElement('div');
    box.style.cssText = 'background:var(--panel,#1e293b);border:1px solid var(--panel-border,#334155);border-radius:10px;padding:24px;width:680px;max-width:90vw;max-height:88vh;overflow-y:auto;color:var(--text,#e2e8f0);box-shadow:0 16px 50px rgba(0,0,0,0.5);';
    box.innerHTML =
      '<h2 style="margin:0 0 8px 0;font-size:18px;display:flex;align-items:center;gap:8px">' +
      '<span>🧪</span> 피킹리스트 기반 샘플 SOLD 확정' +
      '<span style="background:#ef4444;color:#fff;font-size:11px;padding:2px 8px;border-radius:4px;margin-left:auto">취소 불가 (final)</span>' +
      '</h2>' +
      '<p style="color:var(--text-muted,#94a3b8);font-size:13px;margin:0 0 16px 0">' +
      '피킹리스트 <strong>PDF 또는 Excel</strong> 파일을 업로드하면 그 안의 <strong>샘플(1KG) 행</strong>만 추출하여 SOLD 처리합니다.' +
      '<br>본품(MT)은 영향 없음 — 본품은 별도 메뉴(📦 바코드 스캔 → SOLD 확정)에서 처리하세요.' +
      '</p>' +
      '<div style="border:2px dashed var(--panel-border,#334155);border-radius:8px;padding:20px;text-align:center;margin-bottom:12px">' +
      '<input type="file" id="pss-file" accept=".pdf,.xlsx,.xls" style="display:none">' +
      '<button id="pss-pick" class="btn btn-primary" style="padding:8px 20px">📁 피킹리스트 파일 선택 (PDF/Excel)</button>' +
      '<div id="pss-fname" style="margin-top:10px;font-size:13px;color:var(--text-muted,#94a3b8)">선택된 파일 없음</div>' +
      '</div>' +
      '<div id="pss-result" style="display:none;background:var(--bg,#0f172a);border:1px solid var(--panel-border,#334155);border-radius:6px;padding:14px;font-size:13px;margin-bottom:12px"></div>' +
      '<div style="display:flex;gap:8px;justify-content:flex-end">' +
      '<button id="pss-close" class="btn">닫기</button>' +
      '<button id="pss-preview" class="btn btn-primary" disabled>🔍 미리보기 (dry_run)</button>' +
      '<button id="pss-apply" class="btn" style="display:none;background:#ef4444;color:#fff;font-weight:700">✅ 샘플 SOLD 확정 진행</button>' +
      '</div>';
    overlay.appendChild(box);
    document.body.appendChild(overlay);

    var fileInput = box.querySelector('#pss-file');
    var fname     = box.querySelector('#pss-fname');
    var resultEl  = box.querySelector('#pss-result');
    var btnPick   = box.querySelector('#pss-pick');
    var btnClose  = box.querySelector('#pss-close');
    var btnPrev   = box.querySelector('#pss-preview');
    var btnApply  = box.querySelector('#pss-apply');

    btnPick.onclick = function() { fileInput.click(); };
    fileInput.onchange = function() {
      if (fileInput.files && fileInput.files[0]) {
        var f = fileInput.files[0];
        var icon = f.name.toLowerCase().endsWith('.pdf') ? '📄' : '📊';
        fname.textContent = icon + ' ' + f.name + ' (' + (f.size/1024).toFixed(1) + ' KB)';
        btnPrev.disabled = false;
        btnApply.style.display = 'none';
        resultEl.style.display = 'none';
      }
    };
    btnClose.onclick = function() { document.body.removeChild(overlay); };

    function _renderResult(d, isPreview) {
      var s = d.summary || {};
      var matched = (d.preview && d.preview.matched) || [];
      var mismatch = (d.preview && d.preview.mismatch_status) || [];
      var notFound = (d.preview && d.preview.not_found) || [];

      var html = '';
      // 메타 정보
      var meta = [];
      if (d.picking_no) meta.push('피킹No: ' + d.picking_no);
      if (d.customer) meta.push('고객: ' + d.customer);
      if (meta.length) {
        html += '<div style="background:rgba(59,130,246,0.1);border-left:3px solid #3b82f6;padding:6px 10px;margin-bottom:8px;font-size:12px">' + meta.join(' · ') + '</div>';
      }
      // 4분면 배지
      html += '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px">' +
        '<div style="padding:8px;background:rgba(34,197,94,0.1);border:1px solid #22c55e44;border-radius:4px;text-align:center"><div style="color:#22c55e;font-weight:800;font-size:18px">' + (s.match||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">매칭 OK</div></div>' +
        '<div style="padding:8px;background:rgba(245,158,11,0.1);border:1px solid #f59e0b44;border-radius:4px;text-align:center"><div style="color:#f59e0b;font-weight:800;font-size:18px">' + (s.mismatch_status||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">중복 스킵<br>(이미 SOLD)</div></div>' +
        '<div style="padding:8px;background:rgba(239,68,68,0.1);border:1px solid #ef444444;border-radius:4px;text-align:center"><div style="color:#ef4444;font-weight:800;font-size:18px">' + (s.not_found||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">DB에 없음</div></div>' +
        '<div style="padding:8px;background:rgba(59,130,246,0.1);border:1px solid #3b82f644;border-radius:4px;text-align:center"><div style="color:#3b82f6;font-weight:800;font-size:18px">' + (s.total_sample_rows||0) + '</div><div style="font-size:11px;color:var(--text-muted,#94a3b8)">피킹리스트<br>샘플 행</div></div>' +
        '</div>';
      // 상태 분포
      if (matched.length > 0) {
        var prevDist = {};
        matched.forEach(function(m){ var ps = m.previous_status || '?'; prevDist[ps] = (prevDist[ps]||0)+1; });
        var distStr = Object.keys(prevDist).map(function(k){ return k + ' ' + prevDist[k] + '건'; }).join(' · ');
        html += '<div style="background:rgba(34,197,94,0.1);border-left:3px solid #22c55e;padding:6px 10px;margin-bottom:8px;font-size:12px">🔄 샘플 상태 전환: ' + distStr + ' → <strong>SOLD</strong></div>';
      }
      if (!isPreview && s.applied != null) {
        html += '<div style="background:rgba(34,197,94,0.15);border-left:3px solid #22c55e;padding:8px 10px;margin-bottom:8px;font-weight:700;font-size:14px">✅ 샘플 SOLD 확정 완료: inventory <strong>' + s.applied + '</strong>건, sold_table INSERT <strong>' + (s.sold_inserted||0) + '</strong>건</div>';
      }
      function _list(title, rows, color, fmtFn) {
        if (!rows.length) return '';
        var inner = rows.slice(0, 10).map(fmtFn).join('');
        var more = rows.length > 10 ? '<div style="font-size:11px;color:var(--text-muted,#94a3b8);padding:4px 8px">... 외 ' + (rows.length - 10) + '건</div>' : '';
        return '<details style="margin-top:6px"><summary style="cursor:pointer;color:' + color + ';font-weight:600">' + title + ' (' + rows.length + ')</summary>' +
               '<div style="font-family:monospace;font-size:11px;max-height:140px;overflow-y:auto;background:rgba(0,0,0,0.2);padding:6px;border-radius:4px;margin-top:4px">' + inner + more + '</div></details>';
      }
      html += _list('⏸️ 중복 스킵 (이미 SOLD 처리됨)', mismatch, '#f59e0b', function(it){
        return '<div>LOT=' + escapeHtml(it.lot_no||'-') + ' · UID=' + escapeHtml(it.tonbag_uid||'-') + ' · ' + escapeHtml(it.note||'') + '</div>';
      });
      html += _list('❌ DB에 없는 샘플 (처리 안 됨)', notFound, '#ef4444', function(it){
        return '<div>LOT=' + escapeHtml(it.lot_no||'-') + ' · qty=' + escapeHtml(it.qty_kg||'-') + 'KG · ' + escapeHtml(it.note||'') + '</div>';
      });
      if (d.warnings && d.warnings.length) {
        html += _list('🟡 파싱 경고', d.warnings.map(function(w){return {w:w};}), '#94a3b8', function(it){ return '<div>' + escapeHtml(it.w) + '</div>'; });
      }
      return html;
    }

    function _upload(dryRun, onDone) {
      if (!fileInput.files || !fileInput.files[0]) return;
      var fd = new FormData();
      fd.append('file', fileInput.files[0]);
      resultEl.style.display = 'block';
      resultEl.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-muted,#94a3b8)">⏳ ' + (dryRun ? '미리보기' : '샘플 SOLD 확정') + ' 중...</div>';
      btnPrev.disabled = true;
      btnApply.disabled = true;
      fetch('/api/outbound/picking-sample-sold?dry_run=' + (dryRun ? 'true' : 'false'), {
        method: 'POST', body: fd
      }).then(function(r){ return r.json(); }).then(function(d){
        resultEl.innerHTML = _renderResult(d, dryRun);
        btnPrev.disabled = false;
        btnApply.disabled = false;
        if (onDone) onDone(d);
      }).catch(function(e){
        resultEl.innerHTML = '<div style="color:#ef4444;font-weight:700">❌ 실패: ' + escapeHtml(e.message||String(e)) + '</div>';
        btnPrev.disabled = false;
      });
    }

    btnPrev.onclick = function() {
      _upload(true, function(d) {
        var s = d.summary || {};
        if ((s.match||0) > 0) {
          btnApply.style.display = '';
          btnApply.textContent = '✅ 샘플 SOLD 확정 진행 (' + s.match + '건)';
        }
      });
    };
    btnApply.onclick = async function() {
      var n = (btnApply.textContent.match(/\d+/) || [0])[0];
      if (!await window.sqmConfirmAsync('정말 샘플 ' + n +'건을 SOLD 로 확정하시겠습니까?\n\n⚠️ SOLD 는 취소할 수 없습니다.')) return;
      _upload(false, function(d) {
        btnApply.style.display = 'none';
        btnPrev.disabled = true;
        // 페이지 자동 새로고침 (현재 보고 있는 페이지 갱신)
        try {
          var route = window.getCurrentRoute && window.getCurrentRoute();
          if (route === 'picked' && window.loadPickedPage)      { window.loadPickedPage(); }
          else if (route === 'outbound' && window.loadOutboundPage) { window.loadOutboundPage(); }
          else if (route === 'inventory' && window.loadInventoryPage) { window.loadInventoryPage(); }
          else if (route === 'available' && window.loadAvailablePage) { window.loadAvailablePage(); }
          else if (route === 'allocation' && window.loadAllocationPage) { window.loadAllocationPage(); }
        } catch (_e) {}
        try { if (window.refreshSidebarBadges) window.refreshSidebarBadges(); } catch (_e) {}
      });
    };
  }
  window.showPickingSampleSoldModal = showPickingSampleSoldModal;

  window._showExcelUploadModal = _showExcelUploadModal;
  window._showPdfUploadModal = _showPdfUploadModal;
})();
