// D1: Import global stylesheet (design tokens, reset, utilities)
import './styles/global.css';

import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { installApiKeyInterceptor } from './utils/apiAuth';

// Attach the shared-secret header to outgoing /api/ requests. Installed before
// the app renders so no call site can miss it.
installApiKeyInterceptor();

const root = ReactDOM.createRoot(document.getElementById('root'));
root.render(React.createElement(App));
