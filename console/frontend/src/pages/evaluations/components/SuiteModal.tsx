import { useEffect, useState, type ReactElement } from 'react';
import {
  Alert,
  Checkbox,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Tag,
  message,
} from 'antd';
import {
  createSuite,
  updateSuite,
  type EvalEvaluator,
  type EvalSuite,
} from '@/services/evaluations';
import styles from '../index.module.scss';

interface Props {
  open: boolean;
  suite: EvalSuite | null;
  evaluators: EvalEvaluator[];
  scopeLabel: string;
  onClose: () => void;
  onSaved: (saved: EvalSuite) => void;
}

export default function SuiteModal({
  open,
  suite,
  evaluators,
  scopeLabel,
  onClose,
  onSaved,
}: Props): ReactElement {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [replayMode, setReplayMode] = useState<'mock' | 'readonly_guard' | 'live'>('mock');
  const [sampleRate, setSampleRate] = useState(15);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (suite) {
      setName(suite.name);
      setDescription(suite.description);
      setReplayMode(suite.defaultReplayMode);
      setSampleRate(suite.defaultSampleRate);
      setSelectedIds(suite.evaluatorIds || []);
    } else {
      setName('');
      setDescription('');
      setReplayMode('mock');
      setSampleRate(15);
      setSelectedIds(['ev_official_faithfulness', 'ev_official_base_safety']);
    }
  }, [open, suite]);

  const toggleId = (id: string) => {
    setSelectedIds(prev =>
      prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]
    );
  };

  const onlineCount = selectedIds.filter(
    id => !evaluators.find(e => e.id === id)?.requiresReference
  ).length;

  const handleSave = async () => {
    if (!name.trim()) {
      message.warning('请填写套件名称');
      return;
    }
    if (selectedIds.length === 0) {
      message.warning('请至少勾选 1 个评估器');
      return;
    }
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        description: description.trim(),
        evaluatorIds: selectedIds,
        defaultReplayMode: replayMode,
        defaultSampleRate: sampleRate,
      };
      const saved = suite
        ? await updateSuite(suite.id, payload)
        : await createSuite(payload);
      message.success(`已保存评估器套件「${saved.name}」（含 ${saved.evaluatorIds.length} 个评估器）`);
      onSaved(saved);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={handleSave}
      confirmLoading={saving}
      okText="保存评估器套件"
      width={820}
      title={suite ? `编辑自定义评估器套件 · ${suite.name}` : '新建自定义评估器套件'}
    >
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Alert
          type="info"
          showIcon
          message={`归属范围：${scopeLabel}。套件可自由组合官方预置评估器与当前空间自定义评估器，保存后可在新建向导与单 Agent 配置中直接选用。`}
        />
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>套件名称 *</div>
            <Input
              value={name}
              onChange={e => setName(e.target.value)}
              placeholder="如：电商售后合规模板（团队私有）"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
              默认离线工具回放策略
            </div>
            <Select
              style={{ width: '100%' }}
              value={replayMode}
              onChange={setReplayMode}
              options={[
                { value: 'mock', label: 'mock（零副作用回放，推荐含写工具/RPA）' },
                { value: 'readonly_guard', label: 'readonly_guard（放行只读，拦截写工具）' },
                { value: 'live', label: 'live（真实执行全部工具，仅纯查询）' },
              ]}
            />
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1.5fr 0.7fr', gap: 12 }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>适用场景说明</div>
            <Input
              value={description}
              onChange={e => setDescription(e.target.value)}
              placeholder="说明该套件适合哪类 Agent 或 Workflow 使用"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
              默认在线采样率 (%)
            </div>
            <InputNumber
              style={{ width: '100%' }}
              min={1}
              max={100}
              value={sampleRate}
              onChange={v => setSampleRate(Number(v ?? 15))}
            />
          </div>
        </div>

        <div>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              marginBottom: 8,
            }}
          >
            <span style={{ fontSize: 12, fontWeight: 500 }}>
              勾选包含的单个评估器 *
            </span>
            <span className={styles.mono} style={{ color: '#627086' }}>
              已选 {selectedIds.length} 个（离线 {selectedIds.length} · 在线可用 {onlineCount}）
            </span>
          </div>
          <div className={styles.pickerGrid}>
            {evaluators.map(ev => {
              const checked = selectedIds.includes(ev.id);
              return (
                <div
                  key={ev.id}
                  onClick={() => toggleId(ev.id)}
                  className={`${styles.pickerCard} ${checked ? styles.pickerCardSelected : ''}`}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      marginBottom: 6,
                    }}
                  >
                    <strong style={{ fontSize: 13 }}>{ev.name}</strong>
                    <Checkbox checked={checked} />
                  </div>
                  <Space size={4} wrap>
                    <Tag color={ev.readonly ? 'default' : 'blue'}>
                      {ev.readonly ? '官方预置' : '空间自定义'}
                    </Tag>
                    <Tag color={ev.evalType === 'code' ? 'cyan' : 'purple'}>
                      {ev.evalType} · {ev.dataType}
                    </Tag>
                    {ev.requiresReference && <Tag color="orange">仅离线</Tag>}
                    <span className={styles.mono} style={{ color: '#627086' }}>
                      κ={ev.kappa.toFixed(2)}
                    </span>
                  </Space>
                </div>
              );
            })}
          </div>
        </div>
      </Space>
    </Modal>
  );
}
