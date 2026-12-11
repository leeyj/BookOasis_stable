// crud_controller.js – 카테고리 생성/수정/삭제, 스캔/중단, 보관함 이관 및 폼 UI 조작
import { state } from '../state.js';
import * as api from '../api.js';
import { selectCategory } from '../tab_media_library.js';
import { currentTargetLibrary } from './context_menu.js';
import { updateRemoteWarning, enableVFSCheckForRemote, loadGdriveCopyRemotes } from './path_browser.js';
import { loadVideoLibraryView } from '../video_library.js';
import { buildKindOptionsHtml } from './kind_options.js';
import { coverRatioAttr, normalizeCoverAspectRatio } from '../utils/cover_ratio.js';

async function reloadLibrarySidebar() {
  if (state.currentLibraryType === 'video') {
    await loadVideoLibraryView();
  } else if (typeof window.loadLibraries === 'function') {
    await window.loadLibraries();
  }
}

function updateCoverRatioRowVisibility() {
  // 영상강좌 카테고리는 이미 16:9로 강제 고정되어 있어 이 토글이 무의미하므로 숨긴다.
  const row = document.getElementById('library-form-cover-ratio-row');
  if (row) row.style.display = state.currentLibraryType === 'video' ? 'none' : '';
}

function updateHideTitleRowVisibility() {
  // 제목 감추기(넷플릭스 스타일)는 일반/성인 도서 그리드 전용 기능이다.
  const row = document.getElementById('library-form-hide-title-row');
  const isBookSession = state.currentLibraryType === 'general' || state.currentLibraryType === 'adult';
  if (row) row.style.display = isBookSession ? '' : 'none';
}

const MAX_LIBRARY_NAME_LENGTH = 25;
const MAX_LIBRARY_PATHS = 20;
const MAX_LIBRARY_PATH_LINE_LENGTH = 1024;
const MAX_LIBRARY_PATH_TEXT_LENGTH = 8192;

function populateLibraryGroupSelect(selectedGroupId = '') {
  const select = document.getElementById('library-form-group-id');
  if (!select) return;
  const selected = selectedGroupId == null ? '' : String(selectedGroupId);
  select.innerHTML = `<option value="">${i18n.t('modal.ungrouped')}</option>` + (state.libraryGroups || []).map((group) => {
    const groupId = String(group.id);
    const safeName = String(group.name || '')
      .replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    return `<option value="${groupId}"${groupId === selected ? ' selected' : ''}>${safeName}</option>`;
  }).join('');
  select.value = selected;
}

// 카테고리 속성(content_kind) 선택지. 저장된 코드가 목록에 없으면 원문으로 보여 값이 바뀌지 않게 한다.
function populateContentKindSelect(selectedCode = '') {
  const select = document.getElementById('library-form-content-kind');
  if (!select) return;
  const translated = window.i18n?.t?.('modal.content_kind_unspecified');
  const unspecifiedLabel = translated && translated !== 'modal.content_kind_unspecified' ? translated : i18n.t('category.unspecified');
  select.innerHTML = buildKindOptionsHtml(state.libraryKinds, selectedCode, unspecifiedLabel);
  select.value = !selectedCode || selectedCode === 'unspecified' ? '' : String(selectedCode);
}

// 속성 관리 모달에서 종류를 추가/변경/삭제하면 열려 있는 라이브러리 모달의 선택지도 새로 채운다.
window.addEventListener('library:kinds-changed', () => {
  populateContentKindSelect(document.getElementById('library-form-content-kind')?.value || '');
});

export async function triggerAddLibraryGroup() {
  const name = prompt(i18n.t('category.group_new_prompt'));
  if (name === null) return;
  const cleanName = name.trim();
  if (!cleanName || cleanName.length > 25) {
    alert(i18n.t('category.group_name_length'));
    return;
  }
  const formData = new FormData();
  formData.append('type', state.currentLibraryType);
  formData.append('name', cleanName);
  const result = await api.addLibraryGroup(formData);
  if (!result.success) {
    alert(result.error || i18n.t('category.group_add_failed'));
    return;
  }
  await window.loadLibraries?.();
}

export async function triggerEditLibraryGroup(group) {
  const name = prompt(i18n.t('category.group_rename_prompt'), group?.name || '');
  if (name === null) return;
  const formData = new FormData();
  formData.append('type', state.currentLibraryType);
  formData.append('id', group.id);
  formData.append('name', name.trim());
  const result = await api.editLibraryGroup(formData);
  if (!result.success) {
    alert(result.error || i18n.t('category.group_rename_failed'));
    return;
  }
  await window.loadLibraries?.();
}

export async function triggerDeleteLibraryGroup(group) {
  if (!confirm(i18n.t('category.group_delete_confirm', { name: group?.name || '' }))) return;
  const formData = new FormData();
  formData.append('type', state.currentLibraryType);
  formData.append('id', group.id);
  const result = await api.deleteLibraryGroup(formData);
  if (!result.success) {
    alert(result.error || i18n.t('category.group_delete_failed'));
    return;
  }
  await window.loadLibraries?.();
}

export function triggerAddLibrary() {
  console.log('[Category-CRUD] triggerAddLibrary() 진입');
  const modal = document.getElementById('library-form-modal');
  const title = document.getElementById('library-modal-title');
  const form = document.getElementById('library-crud-form');
  
  console.log('[Category-CRUD] modal 검색 결과:', modal, 'form 검색 결과:', form);
  if (!modal || !form) {
    console.error('[Category-CRUD] Error: library-form-modal 또는 library-crud-form 엘리먼트를 찾을 수 없습니다.');
    return;
  }
  form.reset();
  document.getElementById('library-form-id').value = '';
  const addPathEl = document.getElementById('library-form-path');
  if (addPathEl) addPathEl.dataset.originalPath = '';
  populateLibraryGroupSelect('');
  populateContentKindSelect('');
  const remoteEl = document.getElementById('library-form-remote');
  if (remoteEl) {
    remoteEl.checked = false;
    remoteEl.dispatchEvent(new Event('change'));
  }
  updateAdvancedStatusDot(false);
  const advancedDetailsEl = document.getElementById('library-form-advanced-details');
  if (advancedDetailsEl) advancedDetailsEl.open = false;
  const gdriveCopyDetailsEl = document.getElementById('library-form-gdrive-copy-details');
  if (gdriveCopyDetailsEl) gdriveCopyDetailsEl.open = false;

  // 이동 버튼 숨김
  const moveBtn = document.getElementById('library-form-move-btn');
  if (moveBtn) moveBtn.style.display = 'none';

  // Rclone RC URL 초기화 및 숨김
  const rcloneUrlEl = document.getElementById('library-form-rclone-url');
  if (rcloneUrlEl) rcloneUrlEl.value = '';
  const rcloneGroup = document.getElementById('library-form-rclone-url-group');
  if (rcloneGroup) rcloneGroup.style.display = 'none';

  // 아이콘 및 컬러 칩 초기화
  const iconInput = document.getElementById('library-form-icon');
  if (iconInput) iconInput.value = 'fa-book';
  document.querySelectorAll('.category-icon-selector .icon-option').forEach(el => {
    if (el.dataset.icon === 'fa-book') el.classList.add('active');
    else el.classList.remove('active');
  });
  const colorInput = document.getElementById('library-form-color');
  if (colorInput) colorInput.value = '#94a3b8';
  document.querySelectorAll('.category-color-selector .color-option').forEach(el => {
    if (el.dataset.color === '#94a3b8') el.classList.add('active');
    else el.classList.remove('active');
  });
  updateAppearancePreview('fa-book', '#94a3b8');

  const hideCoverEl = document.getElementById('library-form-hide-cover');
  if (hideCoverEl) hideCoverEl.checked = false;

  const coverRatio43El = document.getElementById('library-form-cover-ratio-4-3');
  if (coverRatio43El) coverRatio43El.checked = true;
  updateCoverRatioRowVisibility();

  // 새 카테고리는 제목 감추기(표지만, 마우스를 올리면 제목)가 기본 - 기존 카테고리 설정은 그대로
  const hideTitleEl = document.getElementById('library-form-hide-title');
  if (hideTitleEl) hideTitleEl.checked = true;
  updateHideTitleRowVisibility();

  // loadGdriveCopyRemotes()는 비동기라 <select>가 직전에 연 카테고리의 값을 그대로
  // 들고 있을 수 있다 — updateGdriveSectionVisibility()가 그 값을 읽기 전에 먼저
  // 동기적으로 비워서, 새 카테고리 모달이 항상 접힌 상태로 열리게 한다.
  const gdriveCopyRemoteSelectEl = document.getElementById('library-form-gdrive-copy-remote');
  if (gdriveCopyRemoteSelectEl) gdriveCopyRemoteSelectEl.value = '';
  loadGdriveCopyRemotes('');

  updateGdriveSectionVisibility();

  // 체크박스 변경 감지 바인딩 (최초 1회)
  if (remoteEl && !remoteEl.dataset.listenerBound) {
    remoteEl.dataset.listenerBound = 'true';
    remoteEl.addEventListener('change', (e) => {
      updateRemoteWarning();
      updateAdvancedStatusDot(e.target.checked);
      updateGdriveSectionVisibility();
      if (e.target.checked) {
        enableVFSCheckForRemote();
      }
    });
  }

  // 물리 경로 입력 변경 감지 바인딩 (최초 1회) — 공유 링크 유무에 따라 복사 설정 섹션 갱신
  const pathTextarea = document.getElementById('library-form-path');
  if (pathTextarea && !pathTextarea.dataset.gdriveListenerBound) {
    pathTextarea.dataset.gdriveListenerBound = 'true';
    pathTextarea.addEventListener('input', updateGdriveSectionVisibility);
  }
  // 리모트 선택 변경 감지 바인딩 (최초 1회) — loadGdriveCopyRemotes()가 매번 innerHTML만
  // 바꾸므로 <select> 엘리먼트 자체는 재사용됨, 리스너는 한 번만 걸면 계속 유효하다.
  const gdriveCopyRemoteEl = document.getElementById('library-form-gdrive-copy-remote');
  if (gdriveCopyRemoteEl && !gdriveCopyRemoteEl.dataset.gdriveListenerBound) {
    gdriveCopyRemoteEl.dataset.gdriveListenerBound = 'true';
    gdriveCopyRemoteEl.addEventListener('change', updateGdriveSectionVisibility);
  }

  if (title) {
    title.innerText = (window.i18n && typeof i18n.t === 'function') ? i18n.t('category.add_title') : '카테고리 추가';
  }
  console.log('[Category-CRUD] modal.style.display를 flex로 변경합니다. (이전값: ' + modal.style.display + ')');
  modal.style.display = 'flex';
}

export async function triggerEditLibrary() {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system') return;
  if (currentTargetLibrary.type === 'group') {
    await triggerEditLibraryGroup(currentTargetLibrary);
    return;
  }
  
  const modal = document.getElementById('library-form-modal');
  const title = document.getElementById('library-modal-title');
  const form = document.getElementById('library-crud-form');
  
  if (!modal || !form) return;

  // 이동 버튼 노출 및 텍스트 갱신
  const moveBtn = document.getElementById('library-form-move-btn');
  if (moveBtn) {
    moveBtn.style.display = 'block';
    if (state.currentLibraryType === 'general') {
      moveBtn.innerText = i18n.t('category.move_to_adult');
    } else {
      moveBtn.innerText = i18n.t('category.move_to_general');
    }
  }
  
  const id = currentTargetLibrary.id;
  const name = currentTargetLibrary.name;
  const libraryItem = document.querySelector(`[data-type="custom"][data-id="${id}"]`);
 
  document.getElementById('library-form-id').value = id;
  document.getElementById('library-form-name').value = name;
  const groupIdVal = libraryItem?.dataset?.groupId || '';
  populateLibraryGroupSelect(groupIdVal);
  populateContentKindSelect(libraryItem?.dataset?.contentKind || '');
  
  const pathVal = libraryItem?.dataset?.path || '';
  const pathEl = document.getElementById('library-form-path');
  pathEl.value = pathVal;
  // 저장할 때 빠진 경로를 알리려고 원래 값을 둔다.
  pathEl.dataset.originalPath = pathVal;

  const isRemoteVal = libraryItem?.dataset?.remote || '0';
  const remoteEl = document.getElementById('library-form-remote');
  if (remoteEl) remoteEl.checked = (isRemoteVal === '1');
  updateAdvancedStatusDot(isRemoteVal === '1');
  const advancedDetailsEl = document.getElementById('library-form-advanced-details');
  if (advancedDetailsEl) advancedDetailsEl.open = (isRemoteVal === '1');

  // Rclone RC URL 값 바인딩 (노출 여부는 updateGdriveSectionVisibility()가 일괄 처리)
  const rcloneUrlVal = libraryItem?.dataset?.rcloneUrl || '';
  const rcloneUrlEl = document.getElementById('library-form-rclone-url');
  if (rcloneUrlEl) rcloneUrlEl.value = rcloneUrlVal;

  // 구글 드라이브 연결 리모트 바인딩
  const gdriveCopyRemoteVal = libraryItem?.dataset?.gdriveCopyRemote || '';
  // 이미 리모트가 연결된 카테고리는 열자마자 섹션을 펼쳐서 설정을 바로 보여준다.
  const gdriveCopyDetailsEl = document.getElementById('library-form-gdrive-copy-details');
  if (gdriveCopyDetailsEl) gdriveCopyDetailsEl.open = !!gdriveCopyRemoteVal;
  const gdriveCopyStatusDotEl = document.getElementById('library-form-gdrive-copy-status-dot');
  if (gdriveCopyStatusDotEl) gdriveCopyStatusDotEl.classList.toggle('active', !!gdriveCopyRemoteVal);
  loadGdriveCopyRemotes(gdriveCopyRemoteVal);

  // 물리 경로/원격 체크박스 값이 모두 채워진 뒤 복사 설정 섹션 노출 여부 갱신
  updateGdriveSectionVisibility();
  const pathTextarea = document.getElementById('library-form-path');
  if (pathTextarea && !pathTextarea.dataset.gdriveListenerBound) {
    pathTextarea.dataset.gdriveListenerBound = 'true';
    pathTextarea.addEventListener('input', updateGdriveSectionVisibility);
  }
  const gdriveCopyRemoteEl2 = document.getElementById('library-form-gdrive-copy-remote');
  if (gdriveCopyRemoteEl2 && !gdriveCopyRemoteEl2.dataset.gdriveListenerBound) {
    gdriveCopyRemoteEl2.dataset.gdriveListenerBound = 'true';
    gdriveCopyRemoteEl2.addEventListener('change', updateGdriveSectionVisibility);
  }

  // 아이콘 및 컬러 칩 데이터 바인딩
  const iconVal = libraryItem?.dataset?.icon || 'fa-book';
  const colorVal = libraryItem?.dataset?.color || '#94a3b8';
  
  const iconInput = document.getElementById('library-form-icon');
  if (iconInput) iconInput.value = iconVal;
  document.querySelectorAll('.category-icon-selector .icon-option').forEach(el => {
    if (el.dataset.icon === iconVal) el.classList.add('active');
    else el.classList.remove('active');
  });

  const colorInput = document.getElementById('library-form-color');
  if (colorInput) colorInput.value = colorVal;
  document.querySelectorAll('.category-color-selector .color-option').forEach(el => {
    if (el.dataset.color === colorVal) el.classList.add('active');
    else el.classList.remove('active');
  });
  updateAppearancePreview(iconVal, colorVal);

  const hideCoverVal = libraryItem?.dataset?.hideCover || '0';
  const hideCoverEl = document.getElementById('library-form-hide-cover');
  if (hideCoverEl) hideCoverEl.checked = (hideCoverVal === '1');

  const coverRatioVal = normalizeCoverAspectRatio(libraryItem?.dataset?.coverAspectRatio);
  const coverRatioEl = document.getElementById(`library-form-cover-ratio-${coverRatioAttr(coverRatioVal)}`);
  if (coverRatioEl) coverRatioEl.checked = true;
  updateCoverRatioRowVisibility();

  const hideTitleVal = libraryItem?.dataset?.hideTitle || '0';
  const hideTitleEl = document.getElementById('library-form-hide-title');
  if (hideTitleEl) hideTitleEl.checked = (hideTitleVal === '1');
  updateHideTitleRowVisibility();

  // 체크박스 변경 감지 바인딩 (최초 1회)
  if (remoteEl && !remoteEl.dataset.listenerBound) {
    remoteEl.dataset.listenerBound = 'true';
    remoteEl.addEventListener('change', (e) => {
      updateRemoteWarning();
      updateGdriveSectionVisibility();
      if (e.target.checked) {
        enableVFSCheckForRemote();
      }
    });
  }

  updateRemoteWarning();

  title.innerText = i18n.t('category.edit_title', {id: id});
  modal.style.display = 'flex';
}

export async function triggerDeleteLibrary() {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system') return;
  if (currentTargetLibrary.type === 'group') {
    await triggerDeleteLibraryGroup(currentTargetLibrary);
    return;
  }
  const confirmDel = confirm(i18n.t('category.delete_confirm', {name: currentTargetLibrary.name}));
  if (!confirmDel) return;

  const formData = new FormData();
  formData.append('type', state.currentLibraryType);
  formData.append('id', currentTargetLibrary.id);

  if (typeof window.showGlobalLoadingSpinner === 'function') {
    window.showGlobalLoadingSpinner(i18n.t('category.deleting', { name: currentTargetLibrary.name }));
  }

  try {
    const data = await api.deleteLibrary(formData);
    if (data.success) {
      if (typeof window.hideGlobalLoadingSpinner === 'function') {
        window.hideGlobalLoadingSpinner();
      }
      alert(data.message);
      await reloadLibrarySidebar();

      if (String(state.currentLibraryId) === String(currentTargetLibrary.id)) {
        selectCategory('history');
      }
    } else {
      if (typeof window.hideGlobalLoadingSpinner === 'function') {
        window.hideGlobalLoadingSpinner();
      }
      alert(i18n.t('category.delete_fail', {error: data.error}));
      // 타임아웃이어도 서버에서 삭제가 끝났을 수 있으니 목록을 다시 읽는다.
      await reloadLibrarySidebar();
    }
  } catch (e) {
    if (typeof window.hideGlobalLoadingSpinner === 'function') {
      window.hideGlobalLoadingSpinner();
    }
    console.error('삭제 API 호출 오류:', e);
    alert(i18n.t('category.server_error'));
  }
}

export async function triggerScanLibrary(force = false) {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system') return;
  const id = currentTargetLibrary.id;
  const name = currentTargetLibrary.name;
  const modeText = force ? i18n.t('category.force_scan_started', {name: name}) : i18n.t('category.scan_started', {name: name});

  try {
    const data = await api.triggerLibraryScan(state.currentLibraryType, id, force);
    if (data.success) {
      if (typeof window.showToast === 'function') {
        window.showToast(modeText, 'success');
      } else {
        alert(`${modeText} : ${data.message}`);
      }
    } else {
      alert(i18n.t('category.scan_fail', {error: data.error}));
    }
  } catch (e) {
    console.error('스캔 요청 중 오류 발생:', e);
    alert(i18n.t('category.server_error'));
  }
}

export async function triggerScanLibraryGroup() {
  if (!currentTargetLibrary || currentTargetLibrary.type !== 'group') return;
  const groupId = currentTargetLibrary.id;
  const name = currentTargetLibrary.name;

  try {
    const data = await api.triggerAllLibrariesScan(state.currentLibraryType, false, groupId);
    if (data.success) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('category.scan_group_started', {name: name}), 'success');
      } else {
        alert(`${i18n.t('category.scan_group_started', {name: name})} : ${data.message}`);
      }
    } else {
      alert(i18n.t('category.scan_fail', {error: data.error}));
    }
  } catch (e) {
    console.error('그룹 일괄 스캔 요청 중 오류 발생:', e);
    alert(i18n.t('category.server_error'));
  }
}

export async function triggerScanLibraryCovers() {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system') return;
  const id = currentTargetLibrary.id;
  const name = currentTargetLibrary.name;

  try {
    const data = await api.triggerLibraryCoversScan(state.currentLibraryType, id);
    if (data.success) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('category.cover_scan_started', {name: name}), 'success');
      } else {
        alert(`${i18n.t('category.cover_scan_started', {name: name})} : ${data.message}`);
      }
    } else {
      alert(i18n.t('category.scan_fail', {error: data.error}));
    }
  } catch (e) {
    console.error('스캔 요청 중 오류 발생:', e);
    alert(i18n.t('category.server_error'));
  }
}

export async function triggerLazyScanLibrary() {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system' || currentTargetLibrary.type === 'group') return;
  if (!['general', 'adult', 'audiobook'].includes(String(state.currentLibraryType || '').toLowerCase())) return;

  const id = currentTargetLibrary.id;
  const name = currentTargetLibrary.name;
  try {
    const data = await api.triggerLibraryLazyScan(state.currentLibraryType, id);
    if (typeof window.showToast === 'function') {
      window.showToast(
        data.success ? data.message : (data.error || i18n.t('category.scan_fail', {error: '요청 실패'})),
        data.success ? 'success' : 'error'
      );
    } else if (!data.success) {
      alert(i18n.t('category.scan_fail', {error: data.error}));
    } else {
      alert(i18n.t('category.lazy_queued', { name }));
    }
  } catch (e) {
    console.error('라이브러리 Lazy-Scanner 요청 중 오류 발생:', e);
    if (typeof window.showToast === 'function') {
      window.showToast(i18n.t('category.lazy_request_error'), 'error');
    } else {
      alert(i18n.t('category.server_error'));
    }
  }
}

export async function triggerCancelScanLibrary() {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system') return;
  const id = currentTargetLibrary.id;
  const name = currentTargetLibrary.name;

  try {
    const data = await api.cancelLibraryScan(state.currentLibraryType, id);
    if (data.success) {
      if (typeof window.showToast === 'function') {
        window.showToast(i18n.t('category.cancel_scan_req', {name: name}), 'info');
      } else {
        alert(data.message);
      }
    } else {
      alert(i18n.t('category.cancel_fail', {error: data.error}));
    }
  } catch (e) {
    console.error('중단 요청 중 오류 발생:', e);
    alert(i18n.t('category.server_error'));
  }
}

export function closeLibraryModal() {
  const modal = document.getElementById('library-form-modal');
  if (modal) modal.style.display = 'none';
}

export async function submitLibraryForm(event) {
  if (event) {
    event.preventDefault();
    if (typeof event.stopPropagation === 'function') event.stopPropagation();
  }
  console.log('[Category-CRUD] submitLibraryForm() 진입 완료. (페이지 새로고침 방지 적용)');
  const form = document.getElementById('library-crud-form');
  const formData = new FormData(form);

  const name = String(formData.get('name') || '').trim();
  const physicalPathRaw = String(formData.get('physical_path') || '').replace(/\r/g, '');
  const targetPaths = physicalPathRaw.split('\n').map(p => p.trim()).filter(Boolean);

  if (!name) {
    alert(i18n.t('category.name_required'));
    return;
  }
  if (name.length > MAX_LIBRARY_NAME_LENGTH) {
    alert(i18n.t('category.name_max', { n: MAX_LIBRARY_NAME_LENGTH }));
    return;
  }
  if (physicalPathRaw.length > MAX_LIBRARY_PATH_TEXT_LENGTH) {
    alert(i18n.t('category.path_text_max', { n: MAX_LIBRARY_PATH_TEXT_LENGTH }));
    return;
  }
  if (targetPaths.length > MAX_LIBRARY_PATHS) {
    alert(i18n.t('category.paths_max', { n: MAX_LIBRARY_PATHS }));
    return;
  }
  if (targetPaths.some(p => p.length > MAX_LIBRARY_PATH_LINE_LENGTH)) {
    alert(i18n.t('category.path_line_max', { n: MAX_LIBRARY_PATH_LINE_LENGTH }));
    return;
  }

  formData.append('type', state.currentLibraryType);
  
  const isRemoteChecked = document.getElementById('library-form-remote')?.checked;
  formData.set('is_remote', isRemoteChecked ? '1' : '0');
  const hideCoverChecked = document.getElementById('library-form-hide-cover')?.checked;
  formData.set('hide_cover', hideCoverChecked ? '1' : '0');
  const hideTitleChecked = document.getElementById('library-form-hide-title')?.checked;
  formData.set('hide_title', hideTitleChecked ? '1' : '0');

  const id = formData.get('id');
  const isEdit = !!id;

  // 경로를 빼거나 바꾸면 그 경로의 도서는 다음 스캔(저장 직후)에서 휴지통으로 간다 - 저장 전에 알린다.
  if (isEdit) {
    const normPath = (p) => p.trim().replace(/[\\/]+$/, '');
    const original = String(document.getElementById('library-form-path')?.dataset?.originalPath || '')
      .replace(/\r/g, '').split('\n').map(normPath).filter(Boolean);
    const kept = new Set(targetPaths.map(normPath));
    const removed = original.filter(p => !kept.has(p));
    if (removed.length && !confirm(i18n.t('category.path_removed_confirm', { paths: removed.join('\n') }))) {
      return;
    }
  }

  try {
    const submitBtn = document.getElementById('library-form-submit-btn');
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.innerText = i18n.t('category.processing');
    }

    const submitRequest = async (payload) => {
      if (isEdit) {
        return api.editLibrary(payload);
      }
      return api.addLibrary(payload);
    };

    let result = await submitRequest(formData);
    console.log('[Category-CRUD] API 저장 응답 결과:', result);

    if (result && result.needs_confirmation) {
      const confirmMsg = result.confirm_message || result.error || i18n.t('category.save_error', {error: ''});
      if (!confirm(confirmMsg)) {
        return;
      }
      formData.set('confirm_media_mismatch', '1');
      result = await submitRequest(formData);
      console.log('[Category-CRUD] 미디어 미스매치 확정 후 API 재요청 결과:', result);
    }

    if (result.success) {
      console.log('[Category-CRUD] 카테고리 저장 성공! 모달을 즉시 닫고 목록을 새로고침합니다.');
      closeLibraryModal();
      if (typeof showToast === 'function') {
        showToast(result.message, 'success');
      } else {
        alert(result.message);
      }
      await reloadLibrarySidebar();
      if (isEdit && String(state.currentLibraryId) === String(id)) {
        selectCategory(String(id), true);
      }
    } else {
      console.error('[Category-CRUD] 카테고리 저장 실패:', result ? result.error : '알 수 없는 오류');
      const errDetail = result && result.error ? result.error : i18n.t('category.error_generic');
      alert(`[${i18n.t('category.save_error_title')}]\n${errDetail}`);
    }
  } catch (e) {
    console.error('라이브러리 저장 예외 발생:', e);
    const errDetail = e && e.message ? e.message : String(e);
    alert(`[${i18n.t('category.save_exception_title')}]\n${errDetail}`);
  } finally {
    const submitBtn = document.getElementById('library-form-submit-btn');
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerText = i18n.t('category.save');
    }
  }
}

export async function triggerMoveLibrary() {
  if (!currentTargetLibrary || currentTargetLibrary.type === 'system') return;

  const fromType = state.currentLibraryType;
  const toType = (fromType === 'general') ? 'adult' : 'general';

  // 도서 이관은 서버의 스캔 대기열(library_transfer)이 백그라운드로 처리한다 - 요청은 바로 끝나므로 화면을 잠그지 않는다.
  const targetLabel = (toType === 'general') ? i18n.t('header.general_books') : i18n.t('header.adult_books');
  const confirmMsg = i18n.t('category.move_confirm', { target: targetLabel });
  if (!confirm(confirmMsg)) return;

  const modal = document.getElementById('library-form-modal');
  if (modal) modal.style.display = 'none';

  const formData = new FormData();
  formData.append('id', currentTargetLibrary.id);
  formData.append('from_type', fromType);
  formData.append('to_type', toType);

  try {
    const response = await fetch('/api/media/libraries/transfer', {
      method: 'POST',
      body: formData
    });
    let data;
    try {
      data = await response.json();
    } catch (parseError) {
      // 프록시 오류 페이지(HTML) 등 JSON이 아닌 응답
      data = {success: false, error: `HTTP ${response.status} ${response.statusText}`.trim()};
    }

    if (data.success) {
      alert(data.message || i18n.t('category.move_started'));
    } else {
      alert(i18n.t('category.move_failed', { error: data.error || i18n.t('settings.gen_unknown_error') }));
    }
  } catch (e) {
    console.error('이관 API 오류:', e);
    alert(i18n.t('category.server_timeout'));
  }
  // 성공이면 원본이 이미 목록에서 빠졌고, 실패해도 서버 상태와 맞춘다.
  await reloadLibrarySidebar();
  if (String(state.currentLibraryId) === String(currentTargetLibrary.id)) {
    selectCategory('home');
  }
}

function pathTextHasGdriveShareLine(text) {
  return String(text || '').split('\n').some(line => /drive\.google\.com|^gdrive:/i.test(line.trim()));
}

/**
 * 물리 경로 텍스트에 구글 드라이브 공유 링크가 한 줄이라도 있는지를 매번 다시 읽어
 * 복사 설정 섹션(리모트/로컬 마운트 루트)의 노출·필수 여부를 갱신한다. 공유 링크가
 * 있는 카테고리는 항상 "책을 열 때 그 1권만 복사"하는 뷰어 용도이므로(폴더 전체를
 * 미리 복사해두는 일괄 복사는 카테고리와 무관한 별개 기능으로 분리됨, 2026-08-23)
 * 역할을 고를 필요 없이 리모트 선택 즉시 마운트 루트 자동 감지를 시도한다.
 */
export function updateGdriveSectionVisibility() {
  const pathTextarea = document.getElementById('library-form-path');
  const hasGdriveLine = pathTextHasGdriveShareLine(pathTextarea ? pathTextarea.value : '');

  const rcloneGroup = document.getElementById('library-form-rclone-url-group');
  const gdriveCopyGroup = document.getElementById('library-form-gdrive-copy-group');
  const gdriveCopyRemoteLabel = document.getElementById('library-form-gdrive-copy-remote-label');
  const gdriveCopyRemoteSelect = document.getElementById('library-form-gdrive-copy-remote');
  const remoteEl = document.getElementById('library-form-remote');
  const isRemoteChecked = !!(remoteEl && remoteEl.checked);

  // gdrive-copy-group 자체는 develop_mode가 꺼져 있으면 템플릿에서 아예 렌더링 안 되므로
  // (요소 없음) 매번 null 체크로 안전하게 넘어간다.
  if (!gdriveCopyGroup) return;

  // 이 섹션은 원격(rclone) 설정과 별개 개념이라 기본은 접혀 있다 — 공유 링크가 있어
  // 필수가 된 경우에만 여기서 자동으로 펼친다. (이미 리모트가 연결된 카테고리를 열 때
  // 펼치는 처리는 loadGdriveCopyRemotes()가 비동기라 이 함수 호출 시점엔 select 값이
  // 아직 반영 전일 수 있어, 그 경우는 openLibraryEditModal()이 별도로 직접 처리한다.)
  const gdriveCopyDetailsEl = document.getElementById('library-form-gdrive-copy-details');
  const gdriveCopyStatusDotEl = document.getElementById('library-form-gdrive-copy-status-dot');
  const hasConfiguredRemote = !!(gdriveCopyRemoteSelect && gdriveCopyRemoteSelect.value);
  if (gdriveCopyDetailsEl && (hasGdriveLine || hasConfiguredRemote)) gdriveCopyDetailsEl.open = true;
  if (gdriveCopyStatusDotEl) gdriveCopyStatusDotEl.classList.toggle('active', hasGdriveLine || hasConfiguredRemote);

  // Rclone RC 주소는 "원격 드라이브"(마운트 VFS 새로고침)에만 필요 — 공유 링크는 리모트로 직접 조회한다.
  if (rcloneGroup) rcloneGroup.style.display = isRemoteChecked ? 'block' : 'none';

  if (hasGdriveLine) {
      // 개인 rclone Drive 리모트 없이는 공유 링크가 포함된 카테고리를 저장할 수 없다
      // (하드 게이트) — 더 이상 "선택/실험적" 부가 기능이 아니라 필수 설정이라 항상 노출/필수화.
      if (gdriveCopyRemoteLabel) gdriveCopyRemoteLabel.textContent = '연결할 내 구글 드라이브 리모트 (필수)';
      if (gdriveCopyRemoteSelect) gdriveCopyRemoteSelect.required = true;
  } else {
      if (gdriveCopyRemoteLabel) gdriveCopyRemoteLabel.textContent = '연결할 내 구글 드라이브 리모트 (선택, 실험적)';
      if (gdriveCopyRemoteSelect) gdriveCopyRemoteSelect.required = false;
  }
}

function updateAdvancedStatusDot(isRemoteChecked) {
  const dotEl = document.getElementById('library-form-advanced-status-dot');
  if (dotEl) dotEl.classList.toggle('active', !!isRemoteChecked);
}

function updateAppearancePreview(iconVal, colorVal) {
  const previewIconEl = document.getElementById('library-form-appearance-preview-icon');
  if (previewIconEl) previewIconEl.innerHTML = `<i class="${window.boIcon(iconVal)}"></i>`;
  const previewColorEl = document.getElementById('library-form-appearance-preview-color');
  if (previewColorEl) previewColorEl.style.backgroundColor = colorVal;
}

export function selectIconOption(element) {
  document.querySelectorAll('.category-icon-selector .icon-option').forEach(el => el.classList.remove('active'));
  element.classList.add('active');
  const iconInput = document.getElementById('library-form-icon');
  if (iconInput) iconInput.value = element.dataset.icon;
  updateAppearancePreview(element.dataset.icon, document.getElementById('library-form-color')?.value || '#94a3b8');
}

export function selectColorOption(element) {
  document.querySelectorAll('.category-color-selector .color-option').forEach(el => el.classList.remove('active'));
  element.classList.add('active');
  const colorInput = document.getElementById('library-form-color');
  if (colorInput) colorInput.value = element.dataset.color;
  updateAppearancePreview(document.getElementById('library-form-icon')?.value || 'fa-book', element.dataset.color);
}
