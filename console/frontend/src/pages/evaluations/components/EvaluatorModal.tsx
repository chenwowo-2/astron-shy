import { useEffect, useMemo, useState, type ReactElement } from 'react';
import {
  Alert,
  Button,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  message,
} from 'antd';
import {
  calibrateEvaluator,
  createEvaluator,
  dryRunEvaluator,
  forkEvaluator,
  updateEvaluator,
  type EvalCalibrationSummary,
  type EvalDataset,
  type EvalEvaluator,
  type EvalJudgeModel,
} from '@/services/evaluations';
import styles from '../index.module.scss';

const VAR_DEFAULTS: Record<string, { source: string; path: string; desc: string }> = {
  input: { source: 'trace', path: 'input', desc: '用户原始提问' },
  output: { source: 'trace', path: 'output', desc: 'Agent 最终输出' },
  context: { source: 'observation:retriever', path: 'output', desc: '知识库检索片段' },
  tool_calls: { source: 'observation:tool', path: 'input+output', desc: '工具调用轨迹' },
  expected_output: {
    source: 'dataset_item',
    path: 'expectedOutput',
    desc: '数据集标准答案（仅离线）',
  },
};

interface Props {
  open: boolean;
  evaluator: EvalEvaluator | null;
  creating?: boolean;
  judgeModels: EvalJudgeModel[];
  calibrationDatasets: EvalDataset[];
  targetModelId?: number | null;
  onClose: () => void;
  onSaved: (saved: EvalEvaluator) => void;
  onManageCalibration?: (datasetId: string) => void;
}

export default function EvaluatorModal({
  open,
  evaluator,
  creating = false,
  judgeModels,
  calibrationDatasets,
  targetModelId,
  onClose,
  onSaved,
  onManageCalibration,
}: Props): ReactElement {
  const readonly = Boolean(!creating && evaluator?.readonly);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [evalType, setEvalType] = useState<'llm_as_judge' | 'code'>('llm_as_judge');
  const [dataType, setDataType] = useState<'BOOLEAN' | 'NUMERIC' | 'CATEGORICAL'>('BOOLEAN');
  const [minValue, setMinValue] = useState(0);
  const [maxValue, setMaxValue] = useState(1);
  const [categoriesText, setCategoriesText] = useState('Pass, Partial, Fail');
  const [reasoningInstructions, setReasoningInstructions] = useState('');
  const [valueInstructions, setValueInstructions] = useState('');
  const [prompt, setPrompt] = useState('');
  const [sourceCodeLanguage, setSourceCodeLanguage] = useState<'python' | 'regex_rule'>('python');
  const [sourceCode, setSourceCode] = useState('');
  const [modelKey, setModelKey] = useState<string>('');
  const [calibDsId, setCalibDsId] = useState<string>('');
  const [calibSummary, setCalibSummary] = useState<EvalCalibrationSummary>({});
  const [dryInput, setDryInput] = useState('订单物流查询超时，帮我处理一下');
  const [dryOutput, setDryOutput] = useState('抱歉当前物流查询超时，已为您创建人工跟进工单。');
  const [dryResult, setDryResult] = useState<{
    value: number | string;
    passed: boolean;
    comment: string;
  } | null>(null);
  const [saving, setSaving] = useState(false);
  const [calibrating, setCalibrating] = useState(false);

  useEffect(() => {
    if (!open) return;
    setDryResult(null);
    if (creating || !evaluator) {
      setName('');
      setDescription('');
      setEvalType('llm_as_judge');
      setDataType('BOOLEAN');
      setMinValue(0);
      setMaxValue(1);
      setCategoriesText('Pass, Partial, Fail');
      setReasoningInstructions('先引用上下文与工具返回证据说明理由，再打分');
      setValueInstructions('完全达标输出 1 (Pass)，存在编造或违规输出 0 (Fail)');
      setPrompt(
        '请结合用户问题 {{input}}、知识库片段 {{context}} 与工具记录 {{tool_calls}}，评估回答 {{output}} 是否严格符合当前空间的业务规范。'
      );
      setSourceCodeLanguage('python');
      setSourceCode(
        "def evaluate(input, output, expected_output=None, observations=None):\n    return {'value': 1, 'comment': '校验通过'}\n"
      );
      setModelKey(
        judgeModels[0] ? `${judgeModels[0].source}:${judgeModels[0].id}` : ''
      );
      setCalibDsId(calibrationDatasets[0]?.id || '');
      setCalibSummary({});
      return;
    }
    setName(evaluator.name);
    setDescription(evaluator.description);
    setEvalType(evaluator.evalType);
    setDataType(evaluator.dataType);
    setMinValue(evaluator.minValue ?? 0);
    setMaxValue(evaluator.maxValue ?? 1);
    setCategoriesText(
      evaluator.categories?.length
        ? evaluator.categories.join(', ')
        : 'Pass, Partial, Fail'
    );
    setReasoningInstructions(evaluator.reasoningInstructions || '');
    setValueInstructions(evaluator.valueInstructions || '');
    setPrompt(evaluator.prompt || '');
    setSourceCodeLanguage(evaluator.sourceCodeLanguage || 'python');
    setSourceCode(
      evaluator.sourceCode ||
        "def evaluate(input, output, expected_output=None, observations=None):\n    return {'value': 1, 'comment': '校验通过'}\n"
    );
    setModelKey(
      evaluator.modelId
        ? `${evaluator.modelSource}:${evaluator.modelId}`
        : judgeModels[0]
          ? `${judgeModels[0].source}:${judgeModels[0].id}`
          : ''
    );
    setCalibDsId(
      evaluator.calibrationDatasetId || calibrationDatasets[0]?.id || ''
    );
    setCalibSummary(evaluator.calibrationSummary || {});
  }, [open, creating, evaluator, judgeModels, calibrationDatasets]);

  const detectedVars = useMemo(() => {
    if (evalType === 'code') return [];
    const seen: string[] = [];
    const re = /\{\{\s*([a-zA-Z0-9_]+)\s*\}\}/g;
    let m: RegExpExecArray | null = re.exec(prompt);
    while (m) {
      if (m[1] && !seen.includes(m[1])) seen.push(m[1]);
      m = re.exec(prompt);
    }
    return seen;
  }, [evalType, prompt]);

  const requiresRef = detectedVars.includes('expected_output');
  const selectedModelObj = useMemo(() => {
    const [src, id] = modelKey.split(':');
    return judgeModels.find(
      item => String(item.source) === src && String(item.id) === id
    );
  }, [modelKey, judgeModels]);
  const isSelfBias = Boolean(
    targetModelId &&
      selectedModelObj &&
      selectedModelObj.source === 0 &&
      selectedModelObj.id === targetModelId
  );

  const buildPayload = () => ({
    name: name.trim(),
    description: description.trim(),
    evalType,
    dataType,
    minValue,
    maxValue,
    categories: categoriesText
      .split(',')
      .map(s => s.trim())
      .filter(Boolean),
    reasoningInstructions: reasoningInstructions.trim(),
    valueInstructions: valueInstructions.trim(),
    prompt,
    sourceCodeLanguage,
    sourceCode,
    modelId: selectedModelObj?.id ?? null,
    modelSource: selectedModelObj?.source ?? 0,
    modelName: selectedModelObj?.name ?? '',
    calibrationDatasetId: calibDsId,
  });

  const handleSave = async () => {
    if (!name.trim()) {
      message.warning('请填写评估器名称');
      return;
    }
    setSaving(true);
    try {
      const saved = creating
        ? await createEvaluator(buildPayload())
        : await updateEvaluator(evaluator!.id, buildPayload());
      message.success(
        creating
          ? `已创建自定义评估器「${saved.name}」`
          : `已发布「${saved.name}」${saved.version} 并同步 Langfuse v2`
      );
      onSaved(saved);
    } finally {
      setSaving(false);
    }
  };

  const handleFork = async () => {
    if (!evaluator) return;
    setSaving(true);
    try {
      const copy = await forkEvaluator(evaluator.id);
      message.success(`已复制定制为私有评估器「${copy.name}」，现在可自由编辑`);
      onSaved(copy);
    } finally {
      setSaving(false);
    }
  };

  const handleRunCalib = async () => {
    if (!evaluator) {
      message.info('请先保存评估器，再运行校准验证');
      return;
    }
    if (evalType === 'code') {
      setCalibrating(true);
      try {
        const res = await dryRunEvaluator(evaluator.id, {
          ...buildPayload(),
          input: dryInput,
          output: dryOutput,
        });
        setDryResult(res);
        message.success('代码 / 规则评估器试跑完成');
      } finally {
        setCalibrating(false);
      }
      return;
    }
    if (!calibDsId) {
      message.warning('请先在「数据集库」创建或克隆一个 Judge 校准集（Calibration）');
      return;
    }
    setCalibrating(true);
    try {
      const res = await calibrateEvaluator(evaluator.id, {
        datasetId: calibDsId,
        prompt,
        reasoningInstructions,
        valueInstructions,
        modelId: selectedModelObj?.id,
        modelSource: selectedModelObj?.source,
      });
      setCalibSummary(res);
      message.success(
        `校准完成：Cohen's Kappa = ${(res.kappa ?? 0).toFixed(2)}`
      );
    } finally {
      setCalibrating(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      width={1140}
      title={
        creating
          ? '新建自定义评估器（Langfuse v2 Evaluator）'
          : readonly
            ? `只读查看官方预置评估器 · ${evaluator?.name}`
            : `编辑与校准自定义评估器 · ${evaluator?.name}`
      }
      footer={
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <span style={{ fontSize: 12, color: '#627086' }}>
            同步 Langfuse v4 /api/public/v2/evaluators · LLM 评估器须 κ ≥ 0.75 方可作发布强门禁
          </span>
          <Space>
            <Button onClick={onClose}>取消</Button>
            {readonly ? (
              <Button type="primary" loading={saving} onClick={handleFork}>
                复制定制为私有副本后编辑
              </Button>
            ) : (
              <Button type="primary" loading={saving} onClick={handleSave}>
                {creating ? '创建并同步 Langfuse v2' : '保存发布新版本'}
              </Button>
            )}
          </Space>
        </div>
      }
    >
      {readonly ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 14 }}
          message="官方预置评估器（全平台只读共享）：不可直接修改，点击右下角「复制定制为私有副本后编辑」后仅在当前空间生效。"
        />
      ) : null}

      <div className={styles.modalSplit}>
        <div>
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <div>
                <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                  评估器名称 <code>name</code> *
                </div>
                <Input
                  value={name}
                  disabled={readonly}
                  onChange={e => setName(e.target.value)}
                  placeholder="如：售后防幻觉忠实度"
                />
              </div>
              <div>
                <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                  评估器类型 <code>type</code> *
                </div>
                <Select
                  style={{ width: '100%' }}
                  disabled={readonly}
                  value={evalType}
                  onChange={val => setEvalType(val)}
                  options={[
                    { value: 'llm_as_judge', label: 'LLM-as-a-Judge (llm_as_judge)' },
                    { value: 'code', label: '代码 / 确定性规则 (code)' },
                  ]}
                />
              </div>
            </div>

            <div>
              <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                评估说明 <code>description</code>
              </div>
              <Input
                value={description}
                disabled={readonly}
                onChange={e => setDescription(e.target.value)}
                placeholder="简述该评估器的适用场景与判定边界"
              />
            </div>

            <div className={styles.sectionBox} style={{ marginBottom: 0 }}>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  marginBottom: 8,
                }}
              >
                <span style={{ fontSize: 12, fontWeight: 600 }}>
                  输出分值定义 <code>outputDefinition</code> *
                </span>
                <Tag color={requiresRef ? 'orange' : 'green'}>
                  {evalType === 'code'
                    ? '确定性引擎 · 离线 + 在线通用'
                    : requiresRef
                      ? '仅离线（引用了 {{expected_output}}）'
                      : '离线 + 在线通用'}
                </Tag>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                <div>
                  <div style={{ fontSize: 12, marginBottom: 4 }}>
                    数据类型 <code>dataType</code>
                  </div>
                  <Select
                    style={{ width: '100%' }}
                    disabled={readonly}
                    value={dataType}
                    onChange={val => setDataType(val)}
                    options={[
                      { value: 'BOOLEAN', label: 'BOOLEAN（Pass=1 / Fail=0）' },
                      { value: 'NUMERIC', label: 'NUMERIC（连续数值区间）' },
                      { value: 'CATEGORICAL', label: 'CATEGORICAL（多档位分类）' },
                    ]}
                  />
                </div>
                {dataType === 'NUMERIC' && (
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>
                      区间 <code>minValue ~ maxValue</code>
                    </div>
                    <Space>
                      <InputNumber
                        disabled={readonly}
                        value={minValue}
                        onChange={v => setMinValue(Number(v ?? 0))}
                      />
                      <span>~</span>
                      <InputNumber
                        disabled={readonly}
                        value={maxValue}
                        onChange={v => setMaxValue(Number(v ?? 1))}
                      />
                    </Space>
                  </div>
                )}
                {dataType === 'CATEGORICAL' && (
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>
                      分类枚举 <code>categories</code>
                    </div>
                    <Input
                      disabled={readonly}
                      value={categoriesText}
                      onChange={e => setCategoriesText(e.target.value)}
                    />
                  </div>
                )}
              </div>
              {evalType === 'llm_as_judge' && (
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: '1fr 1fr',
                    gap: 10,
                    marginTop: 8,
                  }}
                >
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>
                      推理依据 <code>scoreReasoningInstructions</code>
                    </div>
                    <Input
                      disabled={readonly}
                      value={reasoningInstructions}
                      onChange={e => setReasoningInstructions(e.target.value)}
                    />
                  </div>
                  <div>
                    <div style={{ fontSize: 12, marginBottom: 4 }}>
                      分值指令 <code>scoreValueInstructions</code>
                    </div>
                    <Input
                      disabled={readonly}
                      value={valueInstructions}
                      onChange={e => setValueInstructions(e.target.value)}
                    />
                  </div>
                </div>
              )}
            </div>

            {evalType === 'llm_as_judge' ? (
              <>
                <div>
                  <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                    裁判模型 <code>modelConfig</code>（复用 Astron 模型管理 · temperature=0）
                  </div>
                  <Select
                    style={{ width: '100%' }}
                    disabled={readonly}
                    value={modelKey || undefined}
                    placeholder="选择当前空间或官方聊天模型"
                    onChange={setModelKey}
                    options={judgeModels.map(m => ({
                      value: `${m.source}:${m.id}`,
                      label: m.label,
                    }))}
                  />
                  {isSelfBias && (
                    <Alert
                      type="warning"
                      showIcon
                      style={{ marginTop: 8 }}
                      message="防自我偏好提醒：裁判模型与当前被测 Agent 使用相同模型，建议切换为异构模型以避免自评虚高。"
                    />
                  )}
                </div>

                <div>
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      marginBottom: 4,
                      flexWrap: 'wrap',
                      gap: 4,
                    }}
                  >
                    <span style={{ fontSize: 12, fontWeight: 500 }}>
                      裁判提示词 <code>prompt</code> *
                    </span>
                    <Space size={4} wrap>
                      {['input', 'output', 'context', 'tool_calls', 'expected_output'].map(
                        v => (
                          <Button
                            key={v}
                            size="small"
                            disabled={readonly}
                            onClick={() => setPrompt(prev => `${prev} {{${v}}}`)}
                          >
                            +{`{{${v}}}`}
                          </Button>
                        )
                      )}
                    </Space>
                  </div>
                  <Input.TextArea
                    rows={6}
                    className={styles.mono}
                    disabled={readonly}
                    value={prompt}
                    onChange={e => setPrompt(e.target.value)}
                  />
                </div>

                <div>
                  <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                    自动解析的变量映射 <code>variableMapping</code>
                  </div>
                  <div className={styles.varMappingBox}>
                    {detectedVars.length === 0 ? (
                      <span style={{ color: '#627086' }}>
                        未检测到模板变量，建议至少引用 {'{{input}}'} 与 {'{{output}}'}
                      </span>
                    ) : (
                      detectedVars.map(v => {
                        const info = VAR_DEFAULTS[v] || {
                          source: 'metadata',
                          path: v,
                          desc: '自定义元数据',
                        };
                        return (
                          <div key={v} className={styles.varRow}>
                            <span>
                              <Tag color="blue">{`{{${v}}}`}</Tag>
                              <span>{info.desc}</span>
                            </span>
                            <span className={styles.mono}>
                              {info.source} → <strong>{info.path}</strong>
                            </span>
                          </div>
                        );
                      })
                    )}
                  </div>
                </div>

                <div>
                  <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                    绑定的校准集（Judge 校准集）
                  </div>
                  <Space style={{ width: '100%' }}>
                    <Select
                      style={{ minWidth: 320 }}
                      value={calibDsId || undefined}
                      placeholder="选择 Calibration 类型数据集"
                      onChange={setCalibDsId}
                      options={calibrationDatasets.map(d => ({
                        value: d.id,
                        label: `${d.name} (${d.itemCount} 条人工金标)`,
                      }))}
                    />
                    {onManageCalibration && (
                      <Button onClick={() => onManageCalibration(calibDsId)}>
                        查看 / 管理校准集
                      </Button>
                    )}
                  </Space>
                </div>
              </>
            ) : (
              <>
                <Alert
                  type="info"
                  showIcon
                  message="本地受限沙箱执行：在 Astron Worker 中以隔离进程 + AST 安全白名单 + 3 秒超时执行，并将分数通过 POST /api/public/scores 回写 Langfuse。"
                />
                <div>
                  <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                    执行语言 <code>sourceCodeLanguage</code> *
                  </div>
                  <Select
                    style={{ width: '100%' }}
                    disabled={readonly}
                    value={sourceCodeLanguage}
                    onChange={val => setSourceCodeLanguage(val)}
                    options={[
                      { value: 'python', label: 'python（受限沙箱 evaluate() 函数）' },
                      { value: 'regex_rule', label: 'regex_rule（逐行正则红线拦截规则）' },
                    ]}
                  />
                </div>
                <div>
                  <div style={{ fontSize: 12, fontWeight: 500, marginBottom: 4 }}>
                    代码 / 正则定义 <code>sourceCode</code> *
                  </div>
                  <Input.TextArea
                    rows={9}
                    className={styles.mono}
                    disabled={readonly}
                    value={sourceCode}
                    onChange={e => setSourceCode(e.target.value)}
                  />
                </div>
              </>
            )}
          </Space>
        </div>

        {/* 右栏：校准工作台 / 代码试跑 */}
        <div className={styles.sectionBox} style={{ marginBottom: 0 }}>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginBottom: 12,
            }}
          >
            <strong>
              {evalType === 'code'
                ? '确定性代码 / 规则试跑验证'
                : 'LLM-as-a-Judge 校准验证工作台'}
            </strong>
            <Button
              type="primary"
              size="small"
              loading={calibrating}
              disabled={creating}
              onClick={handleRunCalib}
            >
              {evalType === 'code' ? '试跑断言测试' : '运行校准验证'}
            </Button>
          </div>

          {evalType === 'code' ? (
            <Space direction="vertical" size={10} style={{ width: '100%' }}>
              <div className={styles.kpiCard}>
                <div className={styles.kpiLabel}>确定性一致率</div>
                <div className={styles.kpiValue} style={{ color: '#15803d' }}>
                  κ = 1.00
                </div>
                <div className={styles.kpiSub}>无模型随机性，可直接开启为发布强门禁</div>
              </div>
              <div>
                <div style={{ fontSize: 12, marginBottom: 4 }}>试跑测试输入 (input)</div>
                <Input.TextArea
                  rows={2}
                  value={dryInput}
                  onChange={e => setDryInput(e.target.value)}
                />
              </div>
              <div>
                <div style={{ fontSize: 12, marginBottom: 4 }}>试跑模型输出 (output)</div>
                <Input.TextArea
                  rows={3}
                  value={dryOutput}
                  onChange={e => setDryOutput(e.target.value)}
                />
              </div>
              {dryResult && (
                <Alert
                  type={dryResult.passed ? 'success' : 'error'}
                  showIcon
                  message={`试跑结果：value = ${dryResult.value} (${dryResult.passed ? 'Pass' : 'Fail'})`}
                  description={dryResult.comment}
                />
              )}
            </Space>
          ) : (
            <Space direction="vertical" size={12} style={{ width: '100%' }}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8 }}>
                <div className={styles.kpiCard}>
                  <div className={styles.kpiLabel}>Cohen's Kappa (κ)</div>
                  <div
                    className={styles.kpiValue}
                    style={{
                      color:
                        (calibSummary.kappa ?? evaluator?.kappa ?? 0) >= 0.75
                          ? '#15803d'
                          : '#b45309',
                    }}
                  >
                    {(calibSummary.kappa ?? evaluator?.kappa ?? 0).toFixed(2)}
                  </div>
                  <div className={styles.kpiSub}>
                    {(calibSummary.kappa ?? evaluator?.kappa ?? 0) >= 0.75
                      ? '已达门禁标准 (≥0.75)'
                      : '待优化 Rubric (<0.75)'}
                  </div>
                </div>
                <div className={styles.kpiCard}>
                  <div className={styles.kpiLabel}>Precision</div>
                  <div className={styles.kpiValue}>
                    {calibSummary.precision ?? '--'}%
                  </div>
                  <div className={styles.kpiSub}>
                    误报 FP = {calibSummary.matrix?.fp ?? '--'}
                  </div>
                </div>
                <div className={styles.kpiCard}>
                  <div className={styles.kpiLabel}>Recall</div>
                  <div className={styles.kpiValue}>
                    {calibSummary.recall ?? '--'}%
                  </div>
                  <div className={styles.kpiSub}>
                    漏报 FN = {calibSummary.matrix?.fn ?? '--'}
                  </div>
                </div>
              </div>

              {calibSummary.matrix && (
                <Table
                  size="small"
                  pagination={false}
                  rowKey="label"
                  columns={[
                    { title: '人工终审 \\ Judge 判定', dataIndex: 'label' },
                    { title: 'Judge 判 Pass', dataIndex: 'p' },
                    { title: 'Judge 判 Fail', dataIndex: 'f' },
                  ]}
                  dataSource={[
                    {
                      label: '人工判 Pass',
                      p: <Tag color="green">TP = {calibSummary.matrix.tp}</Tag>,
                      f: <Tag color="red">FP = {calibSummary.matrix.fp}（过严误报）</Tag>,
                    },
                    {
                      label: '人工判 Fail',
                      p: <Tag color="orange">FN = {calibSummary.matrix.fn}（过松漏报）</Tag>,
                      f: <Tag color="green">TN = {calibSummary.matrix.tn}</Tag>,
                    },
                  ]}
                />
              )}

              <div>
                <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                  人机分歧错题本（{calibSummary.disagreements?.length || 0} 条）
                </div>
                {(calibSummary.disagreements || []).length === 0 ? (
                  <Alert
                    type="info"
                    message="选择左侧校准集后点击「运行校准验证」，系统将对比 Judge 与人工终审金标并列出分歧样本。"
                  />
                ) : (
                  (calibSummary.disagreements || []).map(diff => (
                    <div
                      key={diff.itemId}
                      style={{
                        border: '1px solid #e4eaf3',
                        borderRadius: 8,
                        padding: 10,
                        marginBottom: 8,
                        background: '#fafcff',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          marginBottom: 4,
                        }}
                      >
                        <Space>
                          <Tag color="green">人工: {diff.humanLabel}</Tag>
                          <Tag color="red">Judge: {diff.judgeLabel}</Tag>
                        </Space>
                        <Button
                          size="small"
                          disabled={readonly}
                          onClick={() => {
                            setPrompt(
                              prev =>
                                `${prev}\n\n[校准 Few-shot 判例] 场景：${diff.input} => 正确判定：${diff.humanLabel}（依据：${diff.expectedHint || '人工终审确认'}）`
                            );
                            message.success('已将分歧判例插入左侧 Prompt，可重新运行校准验证');
                          }}
                        >
                          + 插入 Few-shot 判例
                        </Button>
                      </div>
                      <div style={{ fontSize: 12, marginBottom: 4 }}>{diff.input}</div>
                      <div style={{ fontSize: 12, color: '#627086' }}>{diff.judgeReason}</div>
                    </div>
                  ))
                )}
              </div>
            </Space>
          )}
        </div>
      </div>
    </Modal>
  );
}
