import { Component, type ErrorInfo, type ReactNode } from 'react';

import { AppShell } from '@astryxdesign/core/AppShell';
import { Button } from '@astryxdesign/core/Button';
import { Center } from '@astryxdesign/core/Center';
import { EmptyState } from '@astryxdesign/core/EmptyState';
import { Theme } from '@astryxdesign/core/theme';

import { defaultThemeSlug, themes } from '../astryx-themes';
import { resolveInitialColorMode } from '../chatState';

interface ChatErrorBoundaryProps {
  children: ReactNode;
  onReset?: () => void;
}

interface ChatErrorBoundaryState {
  hasError: boolean;
  errorMessage: string | null;
}

export class ChatErrorBoundary extends Component<
  ChatErrorBoundaryProps,
  ChatErrorBoundaryState
> {
  state: ChatErrorBoundaryState = {
    hasError: false,
    errorMessage: null,
  };

  static getDerivedStateFromError(error: unknown): ChatErrorBoundaryState {
    const message =
      error instanceof Error && error.message.trim()
        ? error.message.trim()
        : 'An unexpected UI error occurred. Reload the panel to recover.';
    return {
      hasError: true,
      errorMessage: message,
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('Magnitude Chat UI error:', error, info.componentStack);
  }

  handleReset = (): void => {
    this.setState({ hasError: false, errorMessage: null });
    this.props.onReset?.();
  };

  render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    const colorMode = resolveInitialColorMode();

    return (
      <Theme theme={themes[defaultThemeSlug]} mode={colorMode}>
        <AppShell height="fill" contentPadding={4}>
          <Center width="100%" height="100%" padding={4}>
            <EmptyState
              isCompact
              title="Magnitude Chat hit an unexpected error"
              description={
                this.state.errorMessage ||
                'An unexpected UI error occurred. Reload the panel to recover.'
              }
              actions={
                <Button
                  label="Reload panel"
                  variant="primary"
                  size="sm"
                  onClick={this.handleReset}
                />
              }
            />
          </Center>
        </AppShell>
      </Theme>
    );
  }
}
