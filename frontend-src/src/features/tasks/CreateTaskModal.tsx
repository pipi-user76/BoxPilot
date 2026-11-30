import React, { useEffect } from 'react';
import type { TaskType } from '../../types';
import { FEATURE_META } from './constants';
import { CreateTaskForm, type CreateTaskSuccessResult } from './CreateTaskForm';

export interface CreateTaskModalProps {
  open: boolean;
  defaultType?: TaskType;
  lockType?: boolean;
  onClose: () => void;
  onSuccess: (result: CreateTaskSuccessResult) => void;
}

export const CreateTaskModal: React.FC<CreateTaskModalProps> = ({
  open,
  defaultType = 'WEB_DIGEST',
  lockType = false,
  onClose,
  onSuccess,
}) => {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const title = lockType && FEATURE_META[defaultType] ? FEATURE_META[defaultType].createLabel : '新建任务';

  return (
    <div
      className="tp-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="tp-modal is-wide">
        <header className="tp-modal-head">
          <h2>{title}</h2>
          <button type="button" className="tp-icon-btn" aria-label="关闭新建任务" onClick={onClose}>
            ×
          </button>
        </header>
        <div className="tp-modal-body">
          <CreateTaskForm
            defaultType={defaultType}
            lockType={lockType}
            onCancel={onClose}
            onSuccess={(res) => {
              onClose();
              onSuccess(res);
            }}
          />
        </div>
      </div>
    </div>
  );
};
