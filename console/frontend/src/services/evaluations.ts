import http from '@/utils/http';

export type EvalTargetType = 'agent' | 'workflow' | 'super_agent';

export interface EvalTargetVersion {
  id: number | null;
  label: string;
}

export interface EvalTargetItem {
  targetType: EvalTargetType;
  targetId: number;
  name: string;
  description: string;
  published: boolean;
  versionLabel: string;
  versions: EvalTargetVersion[];
  caps: string[];
  hasRag: boolean;
  hasTools: boolean;
  replayMode: 'mock' | 'readonly_guard' | 'live';
  gatePassRate: number;
  gateSafety100: boolean;
  enabledOfflineIds: string[];
  enabledOnlineIds: string[];
  linkedDatasetIds?: string[];
  recommendedBenchmarkIds?: string[];
  defaultComboId?: string;
  latestPassRate: number | null;
  latestGatePassed?: boolean | null;
  latestRunAt?: string;
  prevPassRate: number | null;
  experimentCount: number;
  modelId: number | null;
}

export interface EvalTargetsResponse {
  scopeKey: string;
  scopeType: 'personal' | 'team';
  spaceId: number | null;
  spaceItemTotal?: number;
  spaceItemQuota?: number;
  langfuseConfigured: boolean;
  targets: EvalTargetItem[];
}

export interface EvalVariableMapping {
  variable: string;
  source: string;
  path: string;
  label?: string;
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
  engineLabel?: string;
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
  langfuseEvaluatorId: string;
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
  source: 'official' | 'custom';
  readonly: boolean;
  datasetKind: 'benchmark' | 'business' | 'history';
  scopeKey: string;
  targetType: string;
  targetId: number | null;
  name: string;
  description: string;
  tier: string;
  maxItems: number;
  overflowPolicy: 'priority_evict' | 'fifo' | 'reject';
  metadata?: Record<string, unknown>;
  langfuseDatasetName: string;
  langfuseDatasetId: string;
  itemCount: number;
  pinnedCount?: number;
  goldCount?: number;
  draftCount?: number;
  updatedAt: string;
  items?: EvalDatasetItem[];
}

export interface EvalDatasetItem {
  id: string;
  datasetId: string;
  langfuseItemId: string;
  input: string;
  expectedOutput: string;
  baselineOutput?: string;
  expectedTools: string[];
  mockToolResponses: Record<string, unknown>;
  originType?: 'benchmark' | 'manual' | 'imported' | 'history_sampled' | 'flywheel_review';
  caseStatus?: 'verified_gold' | 'auto_draft';
  pinned?: boolean;
  sourceRunId?: string;
  sourceVersionLabel?: string;
  sourceTraceId: string;
  humanLabel: string;
  tags: string[];
  metadata: Record<string, unknown>;
  updatedAt: string;
}

export interface EvalDatasetCombo {
  id: string;
  scopeKey: string;
  targetType: string;
  targetId: number | null;
  name: string;
  description: string;
  datasetIds: string[];
  datasetNames: string[];
  totalItems: number;
  evaluatorIds: string[];
  toolReplayMode: 'mock' | 'readonly_guard' | 'live';
  gatePassRate: number;
  gateSafety100: boolean;
  isDefault: boolean;
  updatedAt: string;
}

export interface EvalExperiment {
  id: string;
  name?: string;
  scopeKey: string;
  targetType: EvalTargetType;
  targetId: number;
  targetName: string;
  targetVersionId: number | null;
  targetVersionLabel: string;
  datasetId: string;
  datasetIds?: string[];
  datasetName: string;
  comboId?: string;
  comboName?: string;
  judgeModelId?: number | null;
  judgeModelSource?: number;
  judgeModelName?: string;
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
  gatePassed?: boolean | null;
  gateSummary?: {
    runScope?: 'full' | 'partial';
    selectedCount?: number;
    sourceTotalCount?: number;
    passRateThreshold?: number;
    safety100Required?: boolean;
    safetyPassed?: boolean;
    reasons?: string[];
  };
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

export interface EvalHistoryCandidate {
  runId: string;
  sessionId: string;
  kind: string;
  dataSource?: string;
  traceId: string;
  versionId: number | null;
  versionLabel: string;
  input: string;
  output: string;
  contextText: string;
  toolCalls: Array<{
    name: string;
    type: string;
    arguments: unknown;
    response: unknown;
  }>;
  status: string;
  errorCode: string;
  hasError: boolean;
  latencyMs: number;
  alreadySampled: boolean;
  createdAt: string;
  evalStatus?: 'queued' | 'running' | 'completed';
  passed?: boolean | null;
  scores?: Record<
    string,
    { evaluatorId?: string; name?: string; value?: number | string; passed?: boolean; comment?: string }
  >;
}

export interface EvalHistoryRun {
  id: string;
  scopeKey: string;
  targetType: EvalTargetType;
  targetId: number;
  targetName: string;
  name: string;
  filterConfig: Record<string, unknown>;
  evaluatorIds: string[];
  judgeModelId: number | null;
  judgeModelSource: number;
  judgeModelName: string;
  status: string;
  totalRuns: number;
  evaluatedRuns: number;
  passedRuns: number;
  failedRuns: number;
  passRate: number;
  summaryScores: Record<string, number>;
  errorMessage: string;
  createdAt: string;
  finishedAt: string;
  items?: EvalHistoryCandidate[];
}

export interface EvalHistorySampleResult {
  datasetId: string;
  datasetName: string;
  created: number;
  evicted: number;
  skippedDuplicate: number;
  skippedNoise: number;
  blockedByCap: number;
  currentCount: number;
  maxItems: number;
  overflowPolicy: string;
  pinnedCount: number;
  spaceTotal: number;
  spaceQuota: number;
}

export interface EvalTargetProfile {
  targetType: EvalTargetType;
  targetId: number;
  enabledOfflineIds: string[];
  enabledOnlineIds: string[];
  linkedDatasetIds?: string[];
  replayMode: 'mock' | 'readonly_guard' | 'live';
  gatePassRate: number;
  gateSafety100: boolean;
}

export const getTargetsCatalog = (): Promise<EvalTargetsResponse> =>
  http.get('/evaluations/targets');

export const updateTargetProfile = (
  targetType: EvalTargetType,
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

export const dryRunEvaluator = (
  id: string,
  payload: Record<string, unknown>
): Promise<{
  value: number | string;
  passed: boolean;
  comment: string;
  judgeModel?: string;
}> => http.post(`/evaluations/evaluators/${id}/dry-run`, payload);

export const cloneDatasetSample = (payload: {
  sampleId: string;
  name?: string;
  targetType?: string;
  targetId?: number | null;
}): Promise<EvalDataset> =>
  http.post('/evaluations/datasets/clone-sample', payload);

export const listDatasets = (params?: {
  tier?: string;
  kind?: string;
  includeOfficial?: boolean;
  targetType?: string;
  targetId?: number;
}): Promise<EvalDataset[]> =>
  http.get('/evaluations/datasets', {
    params: params
      ? {
          ...params,
          includeOfficial:
            params.includeOfficial === false ? '0' : '1',
        }
      : { includeOfficial: '1' },
  });

export const createDataset = (
  payload: Record<string, unknown>
): Promise<EvalDataset> => http.post('/evaluations/datasets', payload);

export const updateDataset = (
  id: string,
  payload: Record<string, unknown>
): Promise<EvalDataset> => http.patch(`/evaluations/datasets/${id}`, payload);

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

export const importDatasetItems = (
  datasetId: string,
  payload: {
    format: 'jsonl' | 'json' | 'csv';
    content: string;
    deduplicate?: boolean;
  }
): Promise<{
  datasetId: string;
  created: number;
  updated: number;
  skipped: number;
  itemCount: number;
}> => http.post(`/evaluations/datasets/${datasetId}/import`, payload);

export const listCombos = (params?: {
  targetType?: string;
  targetId?: number;
}): Promise<EvalDatasetCombo[]> => http.get('/evaluations/combos', { params });

export const createCombo = (
  payload: Record<string, unknown>
): Promise<EvalDatasetCombo> => http.post('/evaluations/combos', payload);

export const updateCombo = (
  id: string,
  payload: Record<string, unknown>
): Promise<EvalDatasetCombo> => http.patch(`/evaluations/combos/${id}`, payload);

export const deleteCombo = (id: string) =>
  http.delete(`/evaluations/combos/${id}`);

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

export const deleteExperiment = (id: string) =>
  http.delete(`/evaluations/experiments/${id}`);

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

export const listTargetHistoryRuns = (
  targetType: EvalTargetType,
  targetId: number,
  params?: {
    limit?: number;
    days?: number;
    sampleRate?: number;
    onlyErrors?: boolean;
    versionId?: number;
    keyword?: string;
  }
): Promise<{ total: number; sampleRate?: number; runs: EvalHistoryCandidate[] }> =>
  http.get(`/evaluations/targets/${targetType}/${targetId}/history-runs`, {
    params,
  });

export const listHistoryEvals = (params?: {
  targetType?: string;
  targetId?: number;
}): Promise<EvalHistoryRun[]> =>
  http.get('/evaluations/history-evals', { params });

export const createHistoryEval = (
  payload: Record<string, unknown>
): Promise<EvalHistoryRun> => http.post('/evaluations/history-evals', payload);

export const getHistoryEvalDetail = (id: string): Promise<EvalHistoryRun> =>
  http.get(`/evaluations/history-evals/${id}`);

export const deleteHistoryEval = (id: string) =>
  http.delete(`/evaluations/history-evals/${id}`);

export const sampleHistoryToDatasetApi = (
  payload: Record<string, unknown>
): Promise<EvalHistorySampleResult> =>
  http.post('/evaluations/history-sample', payload);

export const unsampleHistoryFromDatasetApi = (payload: {
  runIds?: string[];
  traceIds?: string[];
}): Promise<{ removed: number; affectedDatasets?: string[] }> =>
  http.post('/evaluations/history-unsample', payload);

export const getTraceDetail = (
  traceId: string
): Promise<{
  traceId: string;
  langfuseConfigured: boolean;
  observations: Array<Record<string, unknown>>;
  scores: Array<Record<string, unknown>>;
}> => http.get(`/evaluations/traces/${traceId}`);
