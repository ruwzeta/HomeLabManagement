import React from 'react';
import { AlertCircle, AlertTriangle, CheckCircle2 } from 'lucide-react';
import { PlanValidation } from '../types';

interface ConflictAlertsProps {
  validation: PlanValidation | null;
}

export const ConflictAlerts: React.FC<ConflictAlertsProps> = ({ validation }) => {
  if (!validation) return null;

  const hasErrors = validation.errors.length > 0;
  const hasWarnings = validation.warnings.length > 0;

  if (!hasErrors && !hasWarnings) {
    return (
      <div className="mb-6 p-4 rounded-xl bg-emerald-950/30 border border-emerald-800/50 flex items-center justify-between text-emerald-400">
        <div className="flex items-center space-x-3">
          <CheckCircle2 className="w-5 h-5 flex-shrink-0 text-emerald-400" />
          <span className="text-sm font-medium">
            Plan is optimal! No port collisions or resource oversubscription detected across your 4 devices.
          </span>
        </div>
        <span className="text-xs bg-emerald-900/50 px-2.5 py-1 rounded-full border border-emerald-700/50">
          Ready for Deployment
        </span>
      </div>
    );
  }

  return (
    <div className="mb-6 space-y-3">
      {hasErrors && (
        <div className="p-4 rounded-xl bg-rose-950/40 border border-rose-800/60 text-rose-300">
          <div className="flex items-center space-x-2.5 font-semibold text-rose-400 mb-2">
            <AlertCircle className="w-5 h-5 flex-shrink-0" />
            <span>Critical Plan Conflicts ({validation.errors.length})</span>
          </div>
          <ul className="list-disc list-inside space-y-1 text-sm text-rose-200/90 pl-1">
            {validation.errors.map((err, idx) => (
              <li key={idx}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {hasWarnings && (
        <div className="p-4 rounded-xl bg-amber-950/40 border border-amber-800/60 text-amber-300">
          <div className="flex items-center space-x-2.5 font-semibold text-amber-400 mb-2">
            <AlertTriangle className="w-5 h-5 flex-shrink-0" />
            <span>Placement Recommendations & Warnings ({validation.warnings.length})</span>
          </div>
          <ul className="list-disc list-inside space-y-1 text-sm text-amber-200/90 pl-1">
            {validation.warnings.map((warn, idx) => (
              <li key={idx}>{warn}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};
