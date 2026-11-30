import React from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import type { TaskType } from '../types';
import { FEATURE_TYPES } from '../features/tasks/constants';
import { CreateTaskForm, type CreateTaskSuccessResult } from '../features/tasks/CreateTaskForm';
import '../features/tasks/tasks.css';

export const CreateTaskPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const rawType = searchParams.get('type') || '';
  const defaultType: TaskType = FEATURE_TYPES.includes(rawType as TaskType)
    ? (rawType as TaskType)
    : 'WEB_DIGEST';

  const handleSuccess = (result: CreateTaskSuccessResult) => {
    const params = new URLSearchParams();
    params.set('type', result.taskType);
    if (result.kind === 'batch' && result.batchId) {
      params.set('q', result.batchId);
    } else if (result.taskId) {
      params.set('task', result.taskId);
    }
    navigate(`/task_list.html?${params.toString()}`);
  };

  return (
    <div className="tp-create-page" data-testid="create-task-page">
      <div className="tp-create-container">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
          <div>
            <h2 style={{ margin: 0 }}>新建任务</h2>
            <p className="tp-note" style={{ margin: '4px 0 0' }}>
              支持网页资料整理、多网页对比、CSV 数据分析、代码仓库体检与网页检查与验收。
            </p>
          </div>
          <button
            type="button"
            className="tp-btn small"
            onClick={() => navigate('/task_list.html')}
          >
            返回任务列表
          </button>
        </div>

        <CreateTaskForm
          defaultType={defaultType}
          onSuccess={handleSuccess}
          onCancel={() => navigate('/task_list.html')}
        />
      </div>
    </div>
  );
};
