# -*- coding: utf-8 -*-
"""오디오북·영상의 작품 전체 진행률 계산 (저장, 상세, 홈이 같이 쓴다)."""


def _seconds(value):
    try:
        return max(0.0, float(value or 0.0))
    except (TypeError, ValueError):
        return 0.0


def overall_progress_pct(items, current_id, current_time, is_completed=False):
    """작품 전체에서 지금 어디쯤인지 0~100으로 돌려준다.

    items: 재생 순서대로 정렬된 트랙/에피소드 행(id, duration).
    current_time: 작품 전체가 아니라 '현재 트랙 안에서의' 초. 그래서 앞 트랙들의 길이를 더해야 한다.
    길이를 모르는 파일(원격 스캔 등)이 하나라도 있으면 시간 대신 몇 번째 파일인지로 계산한다.
    현재 파일을 목록에서 못 찾으면(재스캔으로 id가 바뀐 경우 등) None.
    """
    if is_completed:
        return 100.0
    items = list(items or [])
    if current_id is None and len(items) == 1:
        index = 0
    else:
        index = next((i for i, item in enumerate(items) if str(item.get('id')) == str(current_id)), None)
    if index is None:
        return None

    durations = [_seconds(item.get('duration')) for item in items]
    current = durations[index]
    position = min(_seconds(current_time), current) if current > 0 else 0.0
    if all(duration > 0 for duration in durations):
        pct = (sum(durations[:index]) + position) / sum(durations) * 100.0
    else:
        pct = (index + (position / current if current > 0 else 0.0)) / len(items) * 100.0
    return min(100.0, pct)
