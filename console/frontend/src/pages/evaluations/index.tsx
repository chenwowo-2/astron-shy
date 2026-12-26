import { useCallback, useEffect, useMemo, useState, type ReactElement } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Button, Empty, Input, Space, Spin, Tag } from 'antd';
import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  RightOutlined,
} from '@ant-design/icons';
import {
  getJudgeModels,
  getTargetsCatalog,
  listDatasets,
  listEvaluators,
  type EvalDataset,
  type EvalEvaluator,
  type EvalJudgeModel,
  type EvalTargetItem,
  type EvalTargetType,
} from '@/services/evaluations';
import AgentWorkspace from './components/AgentWorkspace';
import styles from './index.module.scss';

const ROUTE_KIND_MAP: Record<
  string,
  { targetType: EvalTargetType; title: string; subtitle: string; basePath: string }
> = {
  agents: {
    targetType: 'agent',
    title: 'Agent 测评',
    subtitle: '选择一个 Agent 进入专属测评工作台，执行门禁测评或历史数据回归评测',
    basePath: '/evaluation/agents',
  },
  workflows: {
    targetType: 'workflow',
    title: '工作流 测评',
    subtitle: '选择一个工作流进入专属测评工作台，检验节点编排、推理准确度与历史回归',
    basePath: '/evaluation/workflows',
  },
  'super-agents': {
    targetType: 'super_agent',
    title: 'Super Agent 测评',
    subtitle: '选择一个 Super Agent 进入专属测评工作台，验证多智能体协作与发布门禁',
    basePath: '/evaluation/super-agents',
  },
};

export default function EvaluationsPage(): ReactElement {
  const { pathname } = useLocation();
  const navigate = useNavigate();

  // Compatibility redirects
  if (pathname.startsWith('/evaluation/datasets')) {
    return <Navigate to="/resource/eval/datasets" replace />;
  }
  if (pathname.startsWith('/evaluation/evaluators')) {
    return <Navigate to="/resource/eval/evaluators" replace />;
  }
  if (pathname.startsWith('/evaluation/reviews')) {
    return <Navigate to="/evaluation/agents" replace />;
  }

  const routeMatch = pathname.match(/^\/evaluation\/(agents|workflows|super-agents)(?:\/(\d+))?/);
  const routeKind = routeMatch?.[1] || 'agents';
  const routeTargetId = routeMatch?.[2] ? Number(routeMatch[2]) : null;
  const kindMeta = ROUTE_KIND_MAP[routeKind] || ROUTE_KIND_MAP.agents;

  const [loading, setLoading] = useState(true);
  const [scopeType, setScopeType] = useState<'personal' | 'team'>('personal');
  const [targets, setTargets] = useState<EvalTargetItem[]>([]);
  const [evaluators, setEvaluators] = useState<EvalEvaluator[]>([]);
  const [datasets, setDatasets] = useState<EvalDataset[]>([]);
  const [judgeModels, setJudgeModels] = useState<EvalJudgeModel[]>([]);
  const [searchText, setSearchText] = useState('');

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true);
    }
    try {
      const [cat, evs, dss, mods] = await Promise.all([
        getTargetsCatalog(),
        listEvaluators('all'),
        listDatasets({ includeOfficial: true }),
        getJudgeModels(),
      ]);
      setScopeType(cat.scopeType);
      setTargets(cat.targets);
      setEvaluators(evs);
      setDatasets(dss);
      setJudgeModels(mods);
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const kindTargets = useMemo(
    () => targets.filter(t => t.targetType === kindMeta.targetType),
    [targets, kindMeta.targetType]
  );

  const filteredKindTargets = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (!q) return kindTargets;
    return kindTargets.filter(
      t =>
        t.name.toLowerCase().includes(q) ||
        (t.description || '').toLowerCase().includes(q)
    );
  }, [kindTargets, searchText]);

  const activeTarget = useMemo(() => {
    if (routeTargetId === null) return null;
    return kindTargets.find(t => t.targetId === routeTargetId) || null;
  }, [kindTargets, routeTargetId]);

  if (loading) {
    return (
      <div className={styles.page}>
        <div className={styles.loadingWrap}>
          <Spin size="large" />
        </div>
      </div>
    );
  }

  // 1. Single Target Evaluation Workspace
  if (activeTarget) {
    return (
      <AgentWorkspace
        target={activeTarget}
        siblingTargets={kindTargets}
        evaluators={evaluators}
        judgeModels={judgeModels}
        allDatasets={datasets}
        onBackToList={() => navigate(kindMeta.basePath)}
        onSelectTarget={tid => navigate(`${kindMeta.basePath}/${tid}`)}
        onRefreshGlobal={() => void loadAll(true)}
      />
    );
  }

  // 2. Build-aligned Card Catalog (Agent / 工作流 / Super Agent)
  return (
    <div className={styles.page}>
      <div className={styles.pageInner}>
        <div className={styles.pageHeader}>
          <div>
            <h1>{kindMeta.title}</h1>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 4 }}>
              <Tag color={scopeType === 'team' ? 'blue' : 'default'}>
                {scopeType === 'team' ? '团队空间' : '个人空间'}
              </Tag>
              <span className={styles.mutedText} style={{ fontSize: 13 }}>
                {kindMeta.subtitle}
              </span>
            </div>
          </div>
          <Space>
            <Input.Search
              style={{ width: 240 }}
              placeholder={`搜索${kindMeta.title.replace(' 测评', '')}名称`}
              allowClear
              value={searchText}
              onChange={e => setSearchText(e.target.value)}
            />
            <Button onClick={() => navigate('/resource/eval')}>
              管理评测集
            </Button>
          </Space>
        </div>

        {filteredKindTargets.length === 0 ? (
          <div className={styles.card}>
            <Empty
              description={`当前空间暂无可测评的${kindMeta.title.replace(' 测评', '')}`}
            >
              <Button
                type="primary"
                onClick={() =>
                  navigate(
                    routeKind === 'workflows'
                      ? '/space/workflows'
                      : routeKind === 'super-agents'
                        ? '/space/super-agents'
                        : '/space/agent'
                  )
                }
              >
                前往「构建」创建
              </Button>
            </Empty>
          </div>
        ) : (
          <div className={styles.cardGrid}>
            {filteredKindTargets.map(t => (
              <div
                key={`${t.targetType}:${t.targetId}`}
                className={styles.targetCard}
                onClick={() => navigate(`${kindMeta.basePath}/${t.targetId}`)}
              >
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'flex-start',
                    gap: 8,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div
                      style={{
                        fontSize: 15.5,
                        fontWeight: 650,
                        color: '#18243d',
                        marginBottom: 4,
                      }}
                    >
                      {t.name}
                    </div>
                    <Space size={4} wrap>
                      <Tag color={t.published ? 'green' : 'default'}>
                        {t.published ? '已发布' : '草稿'}
                      </Tag>
                      {t.latestGatePassed === true && (
                        <Tag color="success" icon={<CheckCircleOutlined />}>
                          门禁放行
                        </Tag>
                      )}
                      {t.latestGatePassed === false && (
                        <Tag color="error" icon={<CloseCircleOutlined />}>
                          门禁拦截
                        </Tag>
                      )}
                    </Space>
                  </div>
                  <RightOutlined style={{ color: '#8595ad', marginTop: 4 }} />
                </div>

                <div
                  className={`${styles.mutedText} ${styles.clamp2}`}
                  style={{ fontSize: 12.5, minHeight: 36 }}
                >
                  {t.description || '暂无描述'}
                </div>

                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    paddingTop: 10,
                    borderTop: '1px solid #eef2f8',
                    fontSize: 12.5,
                  }}
                >
                  <span>
                    最新通过率：
                    <strong style={{ color: '#18243d' }}>
                      {t.latestPassRate !== null ? `${t.latestPassRate}%` : '未测评'}
                    </strong>
                  </span>
                  <span className={styles.mutedText}>门禁 {t.experimentCount} 次</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
