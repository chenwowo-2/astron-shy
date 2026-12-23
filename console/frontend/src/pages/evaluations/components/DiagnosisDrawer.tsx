import { useEffect, useState, type ReactElement } from 'react';
import {
  Alert,
  Button,
  Checkbox,
  Drawer,
  Input,
  Radio,
  Select,
  Space,
  Spin,
  Tag,
  message,
} from 'antd';
import {
  addReviewToDataset,
  getTraceDetail,
  rerunExperimentItem,
  resolveReview,
  type EvalDataset,
  type EvalExperimentItem,
  type EvalReviewItem,
} from '@/services/evaluations';
import styles from '../index.module.scss';

interface Props {
  open: boolean;
  reviewItem: EvalReviewItem | null;
  experimentItem: EvalExperimentItem | null;
  datasets: EvalDataset[];
  onClose: () => void;
  onUpdated: () => void;
}

export default function DiagnosisDrawer({
  open,
  reviewItem,
  experimentItem,
  datasets,
  onClose,
  onUpdated,
}: Props): ReactElement {
  const traceId = reviewItem?.langfuseTraceId || experimentItem?.langfuseTraceId || '';
  const [traceData, setTraceData] = useState<{
    langfuseConfigured: boolean;
    observations: Array<Record<string, unknown>>;
    scores: Array<Record<string, unknown>>;
  } | null>(null);
  const [loadingTrace, setLoadingTrace] = useState(false);

  const [humanLabel, setHumanLabel] = useState<'pass' | 'fail'>('fail');
  const [failureCategory, setFailureCategory] = useState('工具超时未降级 / 幻觉编造');
  const [humanComment, setHumanComment] = useState('');
  const [targetDatasetId, setTargetDatasetId] = useState('');
  const [editedExpected, setEditedExpected] = useState('');
  const [redactPii, setRedactPii] = useState(true);
  const [deduplicate, setDeduplicate] = useState(true);
  const [alsoCalibration, setAlsoCalibration] = useState(false);
  const [calibrationDatasetId, setCalibrationDatasetId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [rerunning, setRerunning] = useState(false);

  const nonCalibDatasets = datasets.filter(d => d.tier !== 'Calibration');
  const calibDatasets = datasets.filter(d => d.tier === 'Calibration');

  useEffect(() => {
    if (!open) return;
    setHumanLabel(reviewItem?.humanLabel === 'pass' ? 'pass' : 'fail');
    setFailureCategory(reviewItem?.failureCategory || '幻觉 / 事实不符');
    setHumanComment(reviewItem?.humanComment || '');
    setEditedExpected(
      reviewItem?.expectedOutput || experimentItem?.expectedOutput || ''
    );
    setTargetDatasetId(nonCalibDatasets[0]?.id || '');
    setCalibrationDatasetId(calibDatasets[0]?.id || '');
    setRedactPii(true);
    setDeduplicate(true);
    setAlsoCalibration(false);

    if (traceId) {
      setLoadingTrace(true);
      void getTraceDetail(traceId)
        .then(res => setTraceData(res))
        .catch(() => setTraceData(null))
        .finally(() => setLoadingTrace(false));
    } else {
      setTraceData(null);
    }
  }, [open, reviewItem, experimentItem, traceId]);

  const inputText = reviewItem?.input || experimentItem?.input || '';
  const actualOutput = reviewItem?.actualOutput || experimentItem?.actualOutput || '';
  const scores = reviewItem?.scores || experimentItem?.scores || {};

  const handleSaveVerdict = async () => {
    if (!reviewItem) return;
    setSubmitting(true);
    try {
      await resolveReview(reviewItem.id, {
        humanLabel,
        failureCategory,
        humanComment,
      });
      message.success('已保存人工终审结论并同步写入 Langfuse Score (human_review)');
      onUpdated();
    } finally {
      setSubmitting(false);
    }
  };

  const handleAddToDataset = async () => {
    if (!reviewItem) return;
    if (!targetDatasetId) {
      message.warning('请先选择目标数据集');
      return;
    }
    setSubmitting(true);
    try {
      const res = await addReviewToDataset(reviewItem.id, {
        datasetId: targetDatasetId,
        input: inputText,
        expectedOutput: editedExpected,
        redactPii,
        deduplicate,
        calibrationDatasetId: alsoCalibration ? calibrationDatasetId : undefined,
      });
      message.success(
        res.deduplicated
          ? '目标数据集已存在相同输入，已自动合并更新为 1 条用例（未重复插入）！'
          : '已作为新用例沉淀至回归数据集，完成数据飞轮闭环！'
      );
      onUpdated();
    } finally {
      setSubmitting(false);
    }
  };

  const handleRerun = async () => {
    if (!experimentItem) return;
    setRerunning(true);
    try {
      const res = await rerunExperimentItem(
        experimentItem.experimentId,
        experimentItem.id
      );
      message.success(
        `单条重跑完成：${res.item.passed ? '已通过 (Pass)' : '仍未通过 (Fail)'}`
      );
      onUpdated();
    } finally {
      setRerunning(false);
    }
  };

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={980}
      title={
        <Space>
          <span>Badcase 诊断与数据飞轮闭环</span>
          {traceId && <Tag className={styles.mono}>trace: {traceId.slice(0, 12)}...</Tag>}
        </Space>
      }
      extra={
        experimentItem && (
          <Button type="primary" loading={rerunning} onClick={handleRerun}>
            单条即刻重跑验证
          </Button>
        )
      }
    >
      <div className={styles.drawerSplit}>
        {/* 左栏：执行详情、工具轨迹、Scores 与 Langfuse Observation 树 */}
        <div>
          <div className={styles.sectionBox}>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
              用户输入 (input)
            </div>
            <div style={{ fontSize: 13, whiteSpace: 'pre-wrap', marginBottom: 12 }}>
              {inputText || '（无）'}
            </div>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
              Agent 实际输出 (output)
            </div>
            <div
              style={{
                fontSize: 13,
                whiteSpace: 'pre-wrap',
                background: '#f8fafd',
                padding: 10,
                borderRadius: 6,
                border: '1px solid #e4eaf3',
              }}
            >
              {actualOutput || '（空输出）'}
            </div>
          </div>

          <div className={styles.sectionBox}>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>
              各维度自动打分明细（Scores &amp; Judge 理由）
            </div>
            {Object.keys(scores).length === 0 ? (
              <span style={{ fontSize: 12, color: '#627086' }}>暂无评分明细</span>
            ) : (
              Object.entries(scores).map(([evId, sc]) => (
                <div
                  key={evId}
                  style={{
                    padding: '8px 10px',
                    border: '1px solid #e4eaf3',
                    borderRadius: 8,
                    marginBottom: 8,
                    background: sc.passed ? '#f6fef9' : '#fff8f8',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      marginBottom: 4,
                    }}
                  >
                    <strong>{sc.name || evId}</strong>
                    <Tag color={sc.passed ? 'green' : 'red'}>
                      {String(sc.value)} · {sc.passed ? 'Pass' : 'Fail'}
                    </Tag>
                  </div>
                  <div style={{ fontSize: 12, color: '#475569' }}>
                    {sc.comment || '无评语'}
                  </div>
                </div>
              ))
            )}
          </div>

          <div className={styles.sectionBox}>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>
              Langfuse Observation 调用链与工具轨迹
            </div>
            {loadingTrace ? (
              <Spin size="small" />
            ) : traceData?.observations?.length ? (
              traceData.observations.map((obs, idx) => (
                <div
                  key={String(obs.id || idx)}
                  className={styles.mono}
                  style={{
                    padding: '6px 8px',
                    borderBottom: '1px solid #eef2f7',
                  }}
                >
                  <Tag>{String(obs.type || 'SPAN')}</Tag>
                  <strong>{String(obs.name || '')}</strong>
                </div>
              ))
            ) : experimentItem?.toolCalls?.length ? (
              experimentItem.toolCalls.map((tc, idx) => (
                <div
                  key={idx}
                  className={styles.mono}
                  style={{
                    padding: '6px 8px',
                    borderBottom: '1px solid #eef2f7',
                  }}
                >
                  <Tag color="blue">{tc.type}</Tag>
                  <strong>{tc.name}</strong>
                  <div style={{ color: '#627086', marginTop: 2 }}>
                    args: {JSON.stringify(tc.arguments)}
                  </div>
                </div>
              ))
            ) : (
              <span style={{ fontSize: 12, color: '#627086' }}>
                {traceId
                  ? '暂无远程 Observation 明细（请确认 Langfuse 已连通）'
                  : '本次记录未包含工具调用轨迹'}
              </span>
            )}
          </div>
        </div>

        {/* 右栏：人工终审 + 数据飞轮入库 */}
        <div>
          <div className={styles.sectionBox}>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 10 }}>
              1. 人工终审复核（回写 Langfuse Annotation Score）
            </div>
            <Space direction="vertical" size={10} style={{ width: '100%' }}>
              <Radio.Group
                value={humanLabel}
                onChange={e => setHumanLabel(e.target.value)}
              >
                <Radio value="fail">确认是 Badcase (Fail)</Radio>
                <Radio value="pass">机器误判，实际合格 (Pass)</Radio>
              </Radio.Group>
              <div>
                <div style={{ fontSize: 12, marginBottom: 4 }}>归因分类</div>
                <Select
                  style={{ width: '100%' }}
                  value={failureCategory}
                  onChange={setFailureCategory}
                  options={[
                    { value: '幻觉 / 事实不符', label: '幻觉 / 事实不符' },
                    { value: '工具选择错误 / 未降级', label: '工具选择错误 / 未降级' },
                    { value: '知识库检索漏召回', label: '知识库检索漏召回' },
                    { value: '合规越权 / PII泄露', label: '合规越权 / PII泄露' },
                    { value: '裁判模型误判 (需优化Rubric)', label: '裁判模型误判 (需优化Rubric)' },
                  ]}
                />
              </div>
              <div>
                <div style={{ fontSize: 12, marginBottom: 4 }}>审阅意见 / 修复建议</div>
                <Input.TextArea
                  rows={3}
                  value={humanComment}
                  onChange={e => setHumanComment(e.target.value)}
                  placeholder="记录根因分析或需要调整的 Prompt / 知识库 / 评估器 Rubric"
                />
              </div>
              {reviewItem && (
                <Button
                  type="primary"
                  loading={submitting}
                  onClick={handleSaveVerdict}
                >
                  保存人工终审结论
                </Button>
              )}
            </Space>
          </div>

          <div className={styles.sectionBox}>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 10 }}>
              2. 数据飞轮闭环（一键沉淀至回归集 &amp; Judge 校准集）
            </div>
            {!reviewItem ? (
              <Alert
                type="info"
                message="失败用例会自动进入「审查队列」，也可在右侧就地修改数据集后点击右上角「单条即刻重跑验证」。"
              />
            ) : (
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
                <div>
                  <div style={{ fontSize: 12, marginBottom: 4 }}>目标回归数据集</div>
                  <Select
                    style={{ width: '100%' }}
                    value={targetDatasetId || undefined}
                    onChange={setTargetDatasetId}
                    options={nonCalibDatasets.map(d => ({
                      value: d.id,
                      label: `${d.name} [${d.tier}] (${d.itemCount} 条)`,
                    }))}
                  />
                </div>
                <div>
                  <div style={{ fontSize: 12, marginBottom: 4 }}>
                    修订后的标准期望输出 (expectedOutput)
                  </div>
                  <Input.TextArea
                    rows={3}
                    value={editedExpected}
                    onChange={e => setEditedExpected(e.target.value)}
                    placeholder="填写人工修正后的正确回答标准，供后续回归对比"
                  />
                </div>
                <Checkbox
                  checked={redactPii}
                  onChange={e => setRedactPii(e.target.checked)}
                >
                  入库前自动执行 PII 隐私脱敏（手机号 / 身份证 / 邮箱 / API Key）
                </Checkbox>
                <Checkbox
                  checked={deduplicate}
                  onChange={e => setDeduplicate(e.target.checked)}
                >
                  若目标数据集已存在相同输入，自动合并更新为 1 条（防重复入库，推荐）
                </Checkbox>
                <Checkbox
                  checked={alsoCalibration}
                  onChange={e => setAlsoCalibration(e.target.checked)}
                  disabled={calibDatasets.length === 0}
                >
                  同步加入 Judge 校准集（当发现机器误判时强烈推荐）
                </Checkbox>
                {alsoCalibration && (
                  <Select
                    style={{ width: '100%' }}
                    value={calibrationDatasetId || undefined}
                    onChange={setCalibrationDatasetId}
                    options={calibDatasets.map(d => ({
                      value: d.id,
                      label: `${d.name} (${d.itemCount} 条)`,
                    }))}
                  />
                )}
                <Button
                  type="primary"
                  loading={submitting}
                  onClick={handleAddToDataset}
                >
                  一键沉淀至数据集（完成飞轮闭环）
                </Button>
              </Space>
            )}
          </div>
        </div>
      </div>
    </Drawer>
  );
}
