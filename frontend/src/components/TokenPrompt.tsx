import React, { useState } from 'react';
import { KeyRound } from 'lucide-react';
import { setToken } from '../api';

export const TokenPrompt: React.FC<{ onSubmit: () => void }> = ({ onSubmit }) => {
  const [value, setValue] = useState('');

  return (
    <div className="min-h-screen bg-dark-900 flex items-center justify-center p-4">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          setToken(value.trim());
          onSubmit();
        }}
        className="bg-dark-800 border border-dark-700 rounded-2xl max-w-sm w-full p-6 shadow-2xl space-y-4"
      >
        <div className="flex items-center space-x-2 text-white font-bold">
          <KeyRound className="w-5 h-5 text-cyan-400" />
          <span>HomeOrch API token</span>
        </div>
        <p className="text-xs text-gray-400">
          This HomeOrch instance is protected. Enter the value of <code className="text-cyan-400">HOMEORCH_API_TOKEN</code>.
          It is stored in this browser only.
        </p>
        <input
          type="password"
          autoFocus
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="w-full bg-dark-900 border border-dark-600 rounded-lg px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-cyan-500"
        />
        <button
          type="submit"
          disabled={!value.trim()}
          className="w-full py-2 bg-cyan-600 hover:bg-cyan-500 text-white rounded-lg text-sm font-semibold disabled:opacity-50"
        >
          Unlock
        </button>
      </form>
    </div>
  );
};
