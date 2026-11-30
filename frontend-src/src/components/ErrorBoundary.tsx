import React from 'react';

export interface ErrorBoundaryProps {
  children: React.ReactNode;
  onReset?: () => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || '页面发生未预期的渲染异常',
    };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    // Log error details for diagnostics without breaking the fallback UI
    console.error('[BoxPilot ErrorBoundary]', error, info.componentStack);
  }

  private handleReload = (): void => {
    if (this.props.onReset) {
      this.setState({ hasError: false, errorMessage: '' });
      this.props.onReset();
      return;
    }
    window.location.reload();
  };

  render(): React.ReactNode {
    if (this.state.hasError) {
      return (
        <div className="bp-error-boundary" role="alert">
          <div className="bp-error-boundary-card">
            <h2>页面渲染异常</h2>
            <p className="bp-error-boundary-desc">
              应用遇到未预期的错误，已阻止白屏。您可以尝试重新加载页面；若问题持续，请检查任务数据或联系管理员。
            </p>
            {this.state.errorMessage && (
              <pre className="bp-error-boundary-detail">{this.state.errorMessage}</pre>
            )}
            <div className="bp-error-boundary-actions">
              <button
                type="button"
                className="bp-error-boundary-btn"
                onClick={this.handleReload}
              >
                重新加载
              </button>
            </div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
