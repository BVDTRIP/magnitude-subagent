import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import '@astryxdesign/core/reset.css';
import '@astryxdesign/core/astryx.css';

import MagnitudeChatPage from './MagnitudeChatPage';
import { ChatErrorBoundary } from './components/ChatErrorBoundary';

const rootEl = document.getElementById('root');
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <ChatErrorBoundary>
        <MagnitudeChatPage />
      </ChatErrorBoundary>
    </StrictMode>,
  );
}
