import http from '@/utils/http';

export interface EvalTargetVersion {
  id: number | null;
  label: string;
}

export interface EvalTargetItem {
  targetType: 'agent' | 'workflow';
  targetId: number;
  name: string;
  description: string;
  published: boolean;
  versionLabel: string;
  versions: EvalTargetVersion[];
  caps: string[];
  hasRag: boolean;
  hasTools: boolean;
  evalInitialized: boolean;
  suiteId: string;
  suiteName: string;
  recommendedSuiteIds: string[];
  replayMode: 'mock' | 'readonly_guard' | 'live';
  gatePassRate: number;
  gateSafety100: boolean;
  enabledOfflineIds: string[];
  enabledOnlineIds: string[];
  linkedDatasetIds?: string[];
  latestPassRate: number | null;
  prevPassRate: number | null;
  experimentCount: number;
  pendingReviewCount: number;
  modelId: number | null;
}

export interface EvalTargetsResponse {
  scopeKey: string;
  scopeType: 'personal' | 'team';
  spaceId: number | null;
  langfuseConfigured: boolean;
  targets: EvalTargetItem[];
}

export interface EvalVariableMapping {
  variable: string;
  source: string;
  path: string;
  label?: string;
}

export interface EvalCalibrationSummary {
  kappa?: number;
  precision?: number;
  recall?: number;
  accuracy?: number;
  sampleCount?: number;
  gateReady?: boolean;
  datasetId?: string;
  datasetName?: string;
  matrix?: { tp: number; fp: number; fn: number; tn: number };
  disagreements?: Array<{
    itemId: string;
    input: string;
    humanLabel: string;
    judgeLabel: string;
    judgeReason: string;
    expectedHint: string;
  }>;
}

export interface EvalEvaluator {
  id: string;
  source: 'official' | 'custom';
  readonly: boolean;
  scopeKey: string;
  origin: string;
  name: string;
  description: string;
  version: string;
  versionNum: number;
  evalType: 'llm_as_judge' | 'code';
  dataType: 'BOOLEAN' | 'NUMERIC' | 'CATEGORICAL';
  minValue: number;
  maxValue: number;
  categories: string[];
  reasoningInstructions: string;
  valueInstructions: string;
  prompt: string;
  variableMapping: EvalVariableMapping[];
  sourceCodeLanguage: 'python' | 'regex_rule';
  sourceCode: string;
  modelId: number | null;
  modelSource: number;
  modelName: string;
  requiresReference: boolean;
  evalScope: string;
  kappa: number;
  calibrationDatasetId: string;
  calibrationSummary: EvalCalibrationSummary;
  langfuseEvaluatorId: string;
  usedBySuites: Array<{ id: string; name: string; source: string }>;
  updatedAt: string;
}

export interface EvalSuite {
  id: string;
  source: 'official' | 'custom';
  readonly: boolean;
  scopeKey: string;
  baseSuiteId: string;
  name: string;
  description: string;
  evaluatorIds: string[];
  defaultReplayMode: 'mock' | 'readonly_guard' | 'live';
  defaultSampleRate: number;
  updatedAt: string;
}

export interface EvalJudgeModel {
  id: number;
  source: number;
  name: string;
  provider: string;
  domain: string;
  label: string;
}

export interface EvalDataset {
  id: string;
  scopeKey: string;
  targetType: string;
  targetId: number | null;
  name: string;
  description: string;
  tier: 'Regression' | 'Golden' | 'Edge' | 'Calibration';
  langfuseDatasetName: string;
  langfuseDatasetId: string;
  itemCount: number;
  updatedAt: string;
  items?: EvalDatasetItem[];
}

export interface EvalDatasetItem {
  id: string;
  datasetId: string;
  langfuseItemId: string;
  input: string;
  expectedOutput: string;
  expectedTools: string[];
  mockToolResponses: Record<string, unknown>;
  sourceTraceId: string;
  humanLabel: string;
  tags: string[];
  metadata: Record<string, unknown>;
  updatedAt: string;
}

export interface EvalDatasetSample {
  id: string;
  name: string;
  tier: string;
  description: string;
  itemCount: number;
}

export interface EvalExperiment {
  id: string;
  scopeKey: string;
  targetType: 'agent' | 'workflow';
  targetId: number;
  targetName: string;
  targetVersionId: number | null;
  targetVersionLabel: string;
  datasetId: string;
  datasetName: string;
  baselineExperimentId: string;
  evaluatorIds: string[];
  toolReplayMode: 'mock' | 'readonly_guard' | 'live';
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  totalItems: number;
  completedItems: number;
  passedItems: number;
  failedItems: number;
  passRate: number;
  avgLatencyMs: number;
  summaryScores: Record<string, number>;
  langfuseExperimentId: string;
  langfuseExperimentName: string;
  errorMessage: string;
  createdAt: string;
  finishedAt: string;
  items?: EvalExperimentItem[];
}

export interface EvalExperimentItem {
  id: string;
  experimentId: string;
  datasetItemId: string;
  input: string;
  expectedOutput: string;
  actualOutput: string;
  contextText: string;
  toolCalls: Array<{
    name: string;
    type: string;
    arguments: unknown;
    response: unknown;
  }>;
  langfuseTraceId: string;
  status: string;
  passed: boolean;
  scores: Record<
    string,
    {
      evaluatorId: string;
      name: string;
      dataType: string;
      value: number | string;
      passed: boolean;
      comment: string;
    }
  >;
  latencyMs: number;
  errorMessage: string;
}

export interface EvalCompareResult {
  baseExperimentId: string;
  targetExperimentId: string;
  baseVersion: string;
  targetVersion: string;
  basePassRate: number;
  targetPassRate: number;
  passRateDelta: number;
  improvedCount: number;
  regressedCount: number;
  unchangedCount: number;
  metricDeltas: Array<{
    evaluatorId: string;
    baseScore: number;
    targetScore: number;
    delta: number;
  }>;
  items: Array<{
    datasetItemId: string;
    input: string;
    basePassed: boolean;
    targetPassed: boolean;
    baseLatencyMs: number;
    targetLatencyMs: number;
    change: 'improved' | 'regressed' | 'unchanged';
  }>;
}

export interface EvalOnlineRule {
  id: string;
  scopeKey: string;
  targetType: 'agent' | 'workflow';
  targetId: number;
  name: string;
  langfuseTarget: 'observation' | 'trace';
  extraCondition: 'all' | 'tool_err' | 'feedback';
  filterExpression: string;
  samplingRate: number;
  evaluatorIds: string[];
  variableMappingOverride: Record<string, unknown>;
  enabled: boolean;
  langfuseRuleId: string;
  updatedAt: string;
}

export interface EvalReviewItem {
  id: string;
  scopeKey: string;
  targetType: 'agent' | 'workflow';
  targetId: number;
  source: string;
  experimentId: string;
  experimentItemId: string;
  langfuseTraceId: string;
  input: string;
  actualOutput: string;
  expectedOutput: string;
  scores: Record<
    string,
    { name?: string; value: number | string; passed: boolean; comment?: string }
  >;
  humanLabel: string;
  humanComment: string;
  failureCategory: string;
  status: 'pending' | 'resolved' | 'added_to_dataset';
  hitCount?: number;
  assigneeUid: string;
  addedDatasetId: string;
  createdAt: string;
}

export const getTargetsCatalog = (): Promise<EvalTargetsResponse> =>
  http.get('/evaluations/targets');

export const initTargetEvaluation = (
  targetType: 'agent' | 'workflow',
  targetId: number,
  payload: {
    suiteIds: string[];
    datasetMode: string;
    replayMode?: string;
  }
) => http.post(`/evaluations/targets/${targetType}/${targetId}/init`, payload);

export interface EvalTargetProfile {
  targetType: 'agent' | 'workflow';
  targetId: number;
  initialized: boolean;
  suiteId: string;
  suiteName: string;
  enabledOfflineIds: string[];
  enabledOnlineIds: string[];
  overriddenIds: string[];
  linkedDatasetIds?: string[];
  replayMode: 'mock' | 'readonly_guard' | 'live';
  gatePassRate: number;
  gateSafety100: boolean;
}

export const getTargetProfile = (
  targetType: 'agent' | 'workflow',
  targetId: number
): Promise<EvalTargetProfile> =>
  http.get(`/evaluations/targets/${targetType}/${targetId}/profile`);

export const updateTargetProfile = (
  targetType: 'agent' | 'workflow',
  targetId: number,
  payload: Record<string, unknown>
): Promise<EvalTargetProfile> =>
  http.put(`/evaluations/targets/${targetType}/${targetId}/profile`, payload);

export const getJudgeModels = (): Promise<EvalJudgeModel[]> =>
  http.get('/evaluations/models');

export const listEvaluators = (source = 'all'): Promise<EvalEvaluator[]> =>
  http.get('/evaluations/evaluators', { params: { source } });

export const createEvaluator = (
  payload: Record<string, unknown>
): Promise<EvalEvaluator> => http.post('/evaluations/evaluators', payload);

export const updateEvaluator = (
  id: string,
  payload: Record<string, unknown>
): Promise<EvalEvaluator> => http.patch(`/evaluations/evaluators/${id}`, payload);

export const deleteEvaluator = (id: string) =>
  http.delete(`/evaluations/evaluators/${id}`);

export const forkEvaluator = (
  id: string,
  name?: string
): Promise<EvalEvaluator> =>
  http.post(`/evaluations/evaluators/${id}/fork`, name ? { name } : {});

export const dryRunEvaluator = (
  id: string,
  payload: Record<string, unknown>
): Promise<{
  value: number | string;
  passed: boolean;
  comment: string;
  judgeModel?: string;
}> => http.post(`/evaluations/evaluators/${id}/dry-run`, payload);

export const calibrateEvaluator = (
  id: string,
  payload: Record<string, unknown>
): Promise<EvalCalibrationSummary> =>
  http.post(`/evaluations/evaluators/${id}/calibrate`, payload);

export const listSuites = (source = 'all'): Promise<EvalSuite[]> =>
  http.get('/evaluations/suites', { params: { source } });

export const createSuite = (
  payload: Record<string, unknown>
): Promise<EvalSuite> => http.post('/evaluations/suites', payload);

export const updateSuite = (
  id: string,
  payload: Record<string, unknown>
): Promise<EvalSuite> => http.patch(`/evaluations/suites/${id}`, payload);

export const deleteSuite = (id: string) =>
  http.delete(`/evaluations/suites/${id}`);

export const cloneSuite = (id: string, name?: string): Promise<EvalSuite> =>
  http.post(`/evaluations/suites/${id}/clone`, name ? { name } : {});

export const listDatasetSamples = (): Promise<EvalDatasetSample[]> =>
  http.get('/evaluations/datasets/samples');

export const cloneDatasetSample = (payload: {
  sampleId: string;
  name?: string;
  targetType?: string;
  targetId?: number | null;
}): Promise<EvalDataset> =>
  http.post('/evaluations/datasets/clone-sample', payload);

export const listDatasets = (params?: {
  tier?: string;
  targetType?: string;
  targetId?: number;
}): Promise<EvalDataset[]> => http.get('/evaluations/datasets', { params });

export const createDataset = (
  payload: Record<string, unknown>
): Promise<EvalDataset> => http.post('/evaluations/datasets', payload);

export const getDatasetDetail = (id: string): Promise<EvalDataset> =>
  http.get(`/evaluations/datasets/${id}`);

export const deleteDataset = (id: string) =>
  http.delete(`/evaluations/datasets/${id}`);

export const createDatasetItem = (
  datasetId: string,
  payload: Record<string, unknown>
): Promise<EvalDatasetItem> =>
  http.post(`/evaluations/datasets/${datasetId}/items`, payload);

export const updateDatasetItem = (
  datasetId: string,
  itemId: string,
  payload: Record<string, unknown>
): Promise<EvalDatasetItem> =>
  http.patch(`/evaluations/datasets/${datasetId}/items/${itemId}`, payload);

export const deleteDatasetItem = (datasetId: string, itemId: string) =>
  http.delete(`/evaluations/datasets/${datasetId}/items/${itemId}`);

export const listExperiments = (params?: {
  targetType?: string;
  targetId?: number;
}): Promise<EvalExperiment[]> =>
  http.get('/evaluations/experiments', { params });

export const createExperiment = (
  payload: Record<string, unknown>
): Promise<EvalExperiment> => http.post('/evaluations/experiments', payload);

export const getExperimentDetail = (id: string): Promise<EvalExperiment> =>
  http.get(`/evaluations/experiments/${id}`);

export const rerunExperimentItem = (
  experimentId: string,
  itemId: string
): Promise<{ experiment: EvalExperiment; item: EvalExperimentItem }> =>
  http.post(`/evaluations/experiments/${experimentId}/items/${itemId}/rerun`, {});

export const compareExperimentsApi = (
  baseId: string,
  targetId: string
): Promise<EvalCompareResult> =>
  http.get('/evaluations/experiments/compare', {
    params: { baseId, targetId },
  });

export const listOnlineRules = (params?: {
  targetType?: string;
  targetId?: number;
}): Promise<EvalOnlineRule[]> => http.get('/evaluations/rules', { params });

export const createOnlineRule = (
  payload: Record<string, unknown>
): Promise<EvalOnlineRule> => http.post('/evaluations/rules', payload);

export const updateOnlineRule = (
  id: string,
  payload: Record<string, unknown>
): Promise<EvalOnlineRule> => http.patch(`/evaluations/rules/${id}`, payload);

export const deleteOnlineRule = (id: string) =>
  http.delete(`/evaluations/rules/${id}`);

export const runBatchOnlineEval = (payload: {
  targetType: string;
  targetId: number;
  evaluatorId: string;
  limit: number;
}): Promise<{ matchedObservations: number; evaluated: number; failed: number }> =>
  http.post('/evaluations/batch-eval', payload);

export const listReviews = (params?: {
  status?: string;
  targetType?: string;
  targetId?: number;
}): Promise<EvalReviewItem[]> => http.get('/evaluations/reviews', { params });

export const resolveReview = (
  id: string,
  payload: {
    humanLabel: 'pass' | 'fail';
    humanComment?: string;
    failureCategory?: string;
  }
): Promise<EvalReviewItem> =>
  http.post(`/evaluations/reviews/${id}/resolve`, payload);

export const addReviewToDataset = (
  id: string,
  payload: {
    datasetId: string;
    input?: string;
    expectedOutput?: string;
    mockToolResponses?: Record<string, unknown>;
    redactPii?: boolean;
    deduplicate?: boolean;
    calibrationDatasetId?: string;
  }
): Promise<{ action: 'created' | 'updated'; deduplicated: boolean }> =>
  http.post(`/evaluations/reviews/${id}/add-to-dataset`, payload);

export interface EvalLiveTraceRow {
  traceId: string;
  environment: string;
  version: string;
  startTime: string;
  input: string;
  output: string;
  level: string;
  observationCount: number;
  scores: Array<{
    id?: string;
    name?: string;
    value?: number | string;
    comment?: string;
    dataType?: string;
  }>;
}

export const listTargetTraces = (
  targetType: 'agent' | 'workflow',
  targetId: number,
  environment?: string
): Promise<{ langfuseConfigured: boolean; traces: EvalLiveTraceRow[] }> =>
  http.get(`/evaluations/targets/${targetType}/${targetId}/traces`, {
    params: environment ? { environment } : undefined,
  });

export const getTraceDetail = (
  traceId: string
): Promise<{
  traceId: string;
  langfuseConfigured: boolean;
  observations: Array<Record<string, unknown>>;
  scores: Array<Record<string, unknown>>;
}> => http.get(`/evaluations/traces/${traceId}`);
