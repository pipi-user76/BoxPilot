import React from 'react';

export const CreateTaskPage: React.FC = () => {
  return (
    <div className="bp-placeholder-page" data-testid="create-task-page-placeholder">
      <div className="bp-placeholder-card">
        <h2>新建任务</h2>
        <p>支持 WEB_DIGEST、WEB_COMPARE、CSV_ANALYSIS、REPO_CHECK、WEB_ACCEPTANCE 任务创建。</p>
      </div>
    </div>
  );
};
