import { useEffect, useState, type ReactElement } from 'react';
import { Alert, Checkbox, Modal, Select, Space, Tag, message } from 'antd';
import {
  createExperiment,
  type EvalDataset,
  type EvalEvaluator,
  type EvalExperiment,
  type EvalTargetItem,
} from '@/services/evaluations';

interface Props {
  open: boolean;
  target: EvalTargetItem;
  datasets: EvalDataset[];
  evaluators: EvalEvaluator[];
  experiments: EvalExperiment[];
  defaultEvaluatorIds: string[];
  onClose: () => void;
  onCreated: (exp: EvalExperiment) => void;
}

export default function NewExperimentModal({
  open,
  target,
  datasets,
  evaluators,
  experiments,
  defaultEvaluatorIds,
  onClose,
  onCreated,
}: Props): ReactElement {
  const [versionKey, setVersionKey] = useState<string>('draft');
  const [datasetId, setDatasetId] = useState<string>('');
  const [baselineId, setBaselineId] = useState<string>('');
  const [evalIds, setEvalIds] = useState<string[]>([]);
  const [replayMode, setReplayMode] = useState<'mock' | 'readonly_guard' | 'live'>('mock');
  const [submitting, setSubmitting] = useState(false);

  const usableDatasets = datasets.filter(d => d.tier !== 'Calibration');

  useEffect(() => {
    if (!open) return;
    setVersionKey('draft');
    setDatasetId(usableDatasets[0]?.id || '');
    setBaselineId(experiments[0]?.id || '');
    setEvalIds(
      defaultEvaluatorIds.length
        ? defaultEvaluatorIds
        : evaluators.slice(0, 2).map(e => e.id)
    );
    setReplayMode(target.replayMode || (target.hasTools ? 'mock' : 'live'));
  }, [open, target, datasets, experiments, defaultEvaluatorIds, evaluators]);

  const handleOk = async () => {
    if (!datasetId) {
      message.warning('请先选择一个非空数据集');
      return;
    }
    if (evalIds.length === 0) {
      message.warning('请至少勾选 1 个评估器');
      return;
    }
    const verObj = target.versions.find(
      v => (v.id === null ? 'draft' : String(v.id)) === versionKey
    );
    setSubmitting(true);
    try {
      const created = await createExperiment({
        targetType: target.targetType,
        targetId: target.targetId,
        targetVersionId: verObj?.id ?? null,
        targetVersionLabel: verObj?.label || 'Draft',
        datasetId,
        baselineExperimentId: baselineId,
        evaluatorIds: evalIds,
        toolReplayMode: replayMode,
      });
      message.success(`已提交离线实验 ${created.id}，后台 Worker 正在安全回放与打分`);
      onCreated(created);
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
      okText="启动离线实验"
      width={740}
      title={`发起离线批量实验 · ${target.name}`}
    >
      <Space direction="vertical" size={14} style={{ width: '100%' }}>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
              被测版本（支持构建草稿或不可变发布快照）
            </div>
            <Select
              style={{ width: '100%' }}
              value={versionKey}
              onChange={setVersionKey}
              options={target.versions.map(v => ({
                value: v.id === null ? 'draft' : String(v.id),
                label: v.label,
              }))}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
              测试数据集（Langfuse Dataset）*
            </div>
            <Select
              style={{ width: '100%' }}
              value={datasetId || undefined}
              placeholder="选择回归集 / 金标集 / 红线集"
              onChange={setDatasetId}
              options={usableDatasets.map(d => ({
                value: d.id,
                label: `${d.name} [${d.tier}] (${d.itemCount} 条)`,
              }))}
            />
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
              对比基线实验（可选 · 自动算 A/B Diff）
            </div>
            <Select
              style={{ width: '100%' }}
              allowClear
              value={baselineId || undefined}
              placeholder="不对比基线"
              onChange={val => setBaselineId(val || '')}
              options={experiments.map(exp => ({
                value: exp.id,
                label: `${exp.targetVersionLabel} · ${exp.datasetName} (${exp.passRate}%)`,
              }))}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
              离线工具回放保护策略 *
            </div>
            <Select
              style={{ width: '100%' }}
              value={replayMode}
              onChange={setReplayMode}
              options={[
                { value: 'mock', label: 'mock — 预设 Mock JSON 回放（零副作用）' },
                { value: 'readonly_guard', label: 'readonly_guard — 放行只读，拦截写工具' },
                { value: 'live', label: 'live — 真实执行全部工具（仅纯查询/测试环境）' },
              ]}
            />
          </div>
        </div>

        {target.hasTools && replayMode === 'live' && (
          <Alert
            type="warning"
            showIcon
            message="高风险提醒：检测到该 Agent/Workflow 挂载了外部工具/MCP/RPA，选择 live 模式可能产生真实外部写副作用，建议切换为 mock 或 readonly_guard。"
          />
        )}

        <div>
          <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 6 }}>
            本次实验启用的评估器（100% 全量执行，含需 expectedOutput 的离线评估器）*
          </div>
          <Checkbox.Group
            value={evalIds}
            onChange={vals => setEvalIds(vals as string[])}
            style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}
          >
            {evaluators.map(ev => (
              <Checkbox key={ev.id} value={ev.id}>
                <span>{ev.name}</span>{' '}
                {ev.requiresReference && <Tag color="orange">仅离线</Tag>}
              </Checkbox>
            ))}
          </Checkbox.Group>
        </div>

        <Alert
          type="info"
          message="执行链路：Astron 后台 Worker 并发调用 core/agent（携带 environment=evaluation、langfuse.experiment.* 属性与 eval_tool_policy）→ 执行 LLM Judge / 受限代码沙箱评估器 → 通过 POST /api/public/scores 写入 Langfuse Experiment。"
        />
      </Space>
    </Modal>
  );
}
