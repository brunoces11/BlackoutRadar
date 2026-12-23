import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import TargetMode from './components/target-mode/TargetMode';
import './styles.css';

createRoot(document.getElementById('root')!).render(<React.StrictMode><App /><TargetMode /></React.StrictMode>);
