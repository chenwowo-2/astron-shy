import { useEffect, useMemo, useState, type ReactElement } from 'react';
import { Alert, Checkbox, Modal, Select, Space, Tag, message } from 'antd';
import {
  initTargetEvaluation,
  type EvalEvaluator,
  type EvalSuite,
  type EvalTargetItem,
} from '@/services/evaluations';
import styles from '../index.module.scss';

interface Props {
  open: boolean;
  target: EvalTargetItem | null;
  suites: EvalSuite[];
  evaluators: EvalEvaluator[];
  onClose: () => void;
  onInitialized: () => void;
}

export default function InitAgentModal({
  open,
  target,
  suites,
  evaluators,
  onClose,
  onInitialized,
}: Props): ReactElement {
  const [selectedSuites, setSelectedSuites] = useState<string[]>([]);
  const [datasetMode, setDatasetMode] = useState('template_starter');
  const [replayMode, setReplayMode] = useState<'mock' | 'readonly_guard' | 'live'>('mock');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open || !target) return;
    setSelectedSuites(
      target.recommendedSuiteIds.length
        ? target.recommendedSuiteIds
        : ['st_official_chat']
    );
    setDatasetMode('template_starter');
    setReplayMode(target.replayMode || (target.hasTools ? 'mock' : 'live'));
  }, [open, target]);

  const previewEvaluators = useMemo(() => {
    const ids = new Set<string>();
    suites
      .filter(s => selectedSuites.includes(s.id))
      .forEach(s => s.evaluatorIds.forEach(id => ids.add(id)));
    return evaluators.filter(e => ids.has(e.id));
  }, [suites, selectedSuites, evaluators]);

  const toggleSuite = (id: string) => {
    setSelectedSuites(prev =>
      prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]
    );
  };

  const handleOk = async () => {
    if (!target) return;
    setSubmitting(true);
    try {
      await initTargetEvaluation(target.targetType, target.targetId, {
        suiteIds: selectedSuites,
        datasetMode,
        replayMode,
      });
      message.success(`已完成「${target.name}」的测评初始化配置`);
      onInitialized();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={handleOk}
      confirmLoading={submitting}
      okText="完成初始化并进入测评工作台"
      width={760}
      title={target ? `初始化测评配置 · ${target.name}` : '初始化测评配置'}
    >
      <Space direction="vertical" size={14} style={{ width: '100%' }}>
        {target && (
          <Alert
            type="info"
            showIcon
            message={`系统已读取「${target.name}」的构建特征（${target.caps.join(' / ')}），为您推荐以下评估器套件。支持同时勾选官方预置与本空间自定义套件。`}
          />
        )}

        <div>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>
            第 1 步：选择评估器套件（支持官方预置与自定义套件叠加）
          </div>
          <div className={styles.pickerGrid}>
            {suites.map(st => {
              const checked = selectedSuites.includes(st.id);
              return (
                <div
                  key={st.id}
                  onClick={() => toggleSuite(st.id)}
                  className={`${styles.pickerCard} ${checked ? styles.pickerCardSelected : ''}`}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      marginBottom: 4,
                    }}
                  >
                    <Space size={6}>
                      <strong style={{ fontSize: 13 }}>{st.name}</strong>
                      <Tag color={st.readonly ? 'default' : 'blue'}>
                        {st.readonly ? '官方预置' : '空间自定义'}
                      </Tag>
                    </Space>
                    <Checkbox checked={checked} />
                  </div>
                  <div style={{ fontSize: 12, color: '#627086' }}>{st.description}</div>
                </div>
              );
            })}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
            第 2 步：将自动绑定的单个评估器（{previewEvaluators.length} 项）
          </div>
          <Space size={6} wrap>
            {previewEvaluators.length === 0 ? (
              <span style={{ fontSize: 12, color: '#627086' }}>
                空白模式：初始化后可在工作台自由勾选或新建评估器
              </span>
            ) : (
              previewEvaluators.map(ev => (
                <Tag key={ev.id} color={ev.evalType === 'code' ? 'cyan' : 'purple'}>
                  {ev.name}
                </Tag>
              ))
            )}
          </Space>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
              第 3 步：数据集初始化方式（同步 Langfuse Dataset）
            </div>
            <Select
              style={{ width: '100%' }}
              value={datasetMode}
              onChange={setDatasetMode}
              options={[
                {
                  value: 'template_starter',
                  label: '克隆起始回归集（含 3 条示范用例与 Mock 结构，推荐）',
                },
                {
                  value: 'empty_only',
                  label: '新建空白回归数据集（自行录入或从 Badcase 沉淀）',
                },
              ]}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
              默认离线工具回放模式
            </div>
            <Select
              style={{ width: '100%' }}
              value={replayMode}
              onChange={setReplayMode}
              options={[
                { value: 'mock', label: 'mock（预设 Mock 零副作用）' },
                { value: 'readonly_guard', label: 'readonly_guard（拦截写操作）' },
                { value: 'live', label: 'live（真实调用工具）' },
              ]}
            />
          </div>
        </div>
      </Space>
    </Modal>
  );
}
