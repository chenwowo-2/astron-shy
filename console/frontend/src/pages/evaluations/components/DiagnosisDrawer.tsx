import { useEffect, useState, type ReactElement } from 'react';
import { Button, Drawer, Space, Spin, Tag, message } from 'antd';
import {
  getTraceDetail,
  rerunExperimentItem,
  type EvalExperimentItem,
} from '@/services/evaluations';
import styles from '../index.module.scss';

interface Props {
  open: boolean;
  experimentItem: EvalExperimentItem | null;
  onClose: () => void;
  onUpdated: () => void;
}

export default function DiagnosisDrawer({
  open,
  experimentItem,
  onClose,
  onUpdated,
}: Props): ReactElement {
  const traceId = experimentItem?.langfuseTraceId || '';
  const [traceData, setTraceData] = useState<{
    langfuseConfigured: boolean;
    observations: Array<Record<string, unknown>>;
    scores: Array<Record<string, unknown>>;
  } | null>(null);
  const [loadingTrace, setLoadingTrace] = useState(false);
  const [rerunning, setRerunning] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (traceId) {
      setLoadingTrace(true);
      void getTraceDetail(traceId)
        .then(res => setTraceData(res))
        .catch(() => setTraceData(null))
        .finally(() => setLoadingTrace(false));
    } else {
      setTraceData(null);
    }
  }, [open, traceId]);

  const inputText = experimentItem?.input || '';
  const actualOutput = experimentItem?.actualOutput || '';
  const expectedOutput = experimentItem?.expectedOutput || '';

  const normalizedScores = Object.entries(experimentItem?.scores || {}).map(
    ([evId, sc]) => ({
      key: evId,
      name: sc.name || evId,
      value: sc.value,
      passed: sc.passed,
      comment: sc.comment || '',
    })
  );

  const handleRerun = async () => {
    if (!experimentItem) return;
    setRerunning(true);
    try {
      const res = await rerunExperimentItem(
        experimentItem.experimentId,
        experimentItem.id
      );
      message.success(res.item.passed ? '重跑通过 (Pass)' : '重跑未通过 (Fail)');
      onUpdated();
    } finally {
      setRerunning(false);
    }
  };

  const formatPreview = (val: unknown): string => {
    if (val === null || val === undefined) return '';
    if (typeof val === 'string') return val.slice(0, 320);
    try {
      return JSON.stringify(val, null, 2).slice(0, 320);
    } catch {
      return String(val).slice(0, 320);
    }
  };

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={860}
      styles={{ body: { background: '#f6f8fc', padding: 16 } }}
      title={
        <Space wrap>
          <span>用例执行诊断</span>
          {experimentItem &&
            (experimentItem.status === 'pending' || experimentItem.status === 'queued' ? (
              <Tag>排队中</Tag>
            ) : experimentItem.status === 'running' ? (
              <Tag color="processing">运行中...</Tag>
            ) : (
              <Tag color={experimentItem.passed ? 'success' : 'error'}>
                {experimentItem.passed ? '通过' : '不通过'}
              </Tag>
            ))}
        </Space>
      }
      extra={
        experimentItem && (
          <Button type="primary" size="small" loading={rerunning} onClick={handleRerun}>
            单条重跑
          </Button>
        )
      }
    >
      <div className={styles.sectionBox}>
        <div className={styles.fieldLabel}>输入场景</div>
        <div style={{ fontSize: 13, whiteSpace: 'pre-wrap', marginBottom: 14 }}>
          {inputText || '-'}
        </div>
        {expectedOutput && (
          <>
            <div className={styles.fieldLabel} style={{ color: '#137a45' }}>
              参考标准答案
            </div>
            <div
              style={{
                fontSize: 12.5,
                whiteSpace: 'pre-wrap',
                background: '#eefaf3',
                padding: '8px 10px',
                borderRadius: 7,
                border: '1px solid #bcead0',
                marginBottom: 14,
              }}
            >
              {expectedOutput}
            </div>
          </>
        )}
        <div className={styles.fieldLabel}>实际输出</div>
        <div
          className={styles.codeBox}
          style={{ maxHeight: 240, fontFamily: 'inherit', fontSize: 13 }}
        >
          {experimentItem?.errorMessage || actualOutput || '-'}
        </div>
      </div>

      <div className={styles.sectionBox}>
        <div className={styles.fieldLabel} style={{ marginBottom: 10 }}>
          各维度评分明细
        </div>
        {normalizedScores.length === 0 ? (
          <span style={{ fontSize: 12, color: '#607089' }}>暂无评分</span>
        ) : (
          normalizedScores.map(sc => (
            <div
              key={sc.key}
              style={{
                padding: '10px 12px',
                border: `1px solid ${sc.passed ? '#bcead0' : '#fac5cb'}`,
                borderRadius: 8,
                marginBottom: 8,
                background: sc.passed ? '#f6fef9' : '#fff8f8',
              }}
            >
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                }}
              >
                <strong>{sc.name}</strong>
                <Tag color={sc.passed ? 'green' : 'red'}>
                  {sc.passed ? '通过' : '不通过'} · {String(sc.value)}
                </Tag>
              </div>
              {sc.comment && <div className={styles.scoreComment}>{sc.comment}</div>}
            </div>
          ))
        )}
      </div>

      <div className={styles.sectionBox} style={{ marginBottom: 0 }}>
        <div className={styles.fieldLabel} style={{ marginBottom: 10 }}>
          调用轨迹
        </div>
        {loadingTrace ? (
          <Spin size="small" />
        ) : traceData?.observations?.length ? (
          traceData.observations.map((obs, idx) => {
            const level = String(obs.level || '');
            const meta = (obs.metadata || {}) as Record<string, unknown>;
            const isErr = level === 'ERROR';
            const isMock = Boolean(meta['astron.agent.tool.mocked'] || meta.mocked);
            const obsClass = isErr
              ? `${styles.obsItem} ${styles.obsItemErr}`
              : isMock
                ? `${styles.obsItem} ${styles.obsItemMock}`
                : styles.obsItem;
            const previewOut = formatPreview(obs.output || obs.input);
            return (
              <div key={String(obs.id || idx)} className={obsClass}>
                <div className={styles.obsHead}>
                  <Space size={6}>
                    <Tag color={isMock ? 'purple' : isErr ? 'red' : 'blue'}>
                      {String(obs.type || 'SPAN')}
                    </Tag>
                    <span>{String(obs.name || 'observation')}</span>
                    {isMock && <Tag color="purple">Mock</Tag>}
                    {isErr && <Tag color="red">ERROR</Tag>}
                  </Space>
                  {obs.latency !== undefined && (
                    <span className={styles.mono} style={{ color: '#607089' }}>
                      {Number(obs.latency).toFixed(2)}s
                    </span>
                  )}
                </div>
                {previewOut && <div className={styles.codeBox}>{previewOut}</div>}
              </div>
            );
          })
        ) : experimentItem?.toolCalls?.length ? (
          experimentItem.toolCalls.map((tc, idx) => {
            const isUnconfiguredMock =
              tc.response &&
              typeof tc.response === 'object' &&
              Boolean((tc.response as Record<string, unknown>).unconfigured_mock);
            return (
              <div key={idx} className={`${styles.obsItem} ${styles.obsItemMock}`}>
                <div className={styles.obsHead}>
                  <Space size={6}>
                    <Tag color="purple">{tc.type}</Tag>
                    <span>{tc.name}</span>
                    {isUnconfiguredMock && (
                      <Tag color="warning">未配置模拟返回（默认占位）</Tag>
                    )}
                  </Space>
                </div>
                <div className={styles.codeBox}>
                  Args: {JSON.stringify(tc.arguments)}
                  {tc.response !== undefined ? `\nResponse: ${formatPreview(tc.response)}` : ''}
                </div>
              </div>
            );
          })
        ) : (
          <span style={{ fontSize: 12, color: '#607089' }}>无调用轨迹</span>
        )}
      </div>
    </Drawer>
  );
}
