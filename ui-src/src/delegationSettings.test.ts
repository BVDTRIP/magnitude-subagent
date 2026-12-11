import { describe, expect, it } from 'vitest';
import { chatDelegationChoices, newChatDelegationArgs, sessionDelegationLabel, type ChatDelegation } from './chatState';

describe('new chat delegation settings', () => {
  it.each([
    ['off', { enable_subagents: false }],
    ['researcher', { enable_subagents: true, subagent_roles: ['researcher'] }],
    ['reviewer', { enable_subagents: true, subagent_roles: ['reviewer'] }],
    ['both', { enable_subagents: true, subagent_roles: ['researcher', 'reviewer'] }],
  ] as const)('sends exact MCP arguments for %s', (choice, expected) => {
    expect(newChatDelegationArgs(choice as ChatDelegation)).toEqual(expected);
  });

  it('displays the actual persisted roles rather than the new-chat preference', () => {
    expect(sessionDelegationLabel({ enable_subagents: true, subagent_roles: ['reviewer'], mode: 'readonly' })).toBe('Sub-agents: reviewer');
    expect(sessionDelegationLabel({ enable_subagents: true, mode: 'coding' })).toBe('Sub-agents: default roles');
    expect(sessionDelegationLabel({ enable_subagents: false })).toBe('Sub-agents: off');
    expect(sessionDelegationLabel(null)).toBe('Sub-agents: session settings');
  });

  it.each(['planner', 'qa'] as const)('offers %s and round-trips the chosen role', role => {
    const choice = chatDelegationChoices.find(choice => choice.value === role);
    expect(choice).toBeDefined();
    const args = newChatDelegationArgs(choice!.value);
    expect(args).toEqual({ enable_subagents: true, subagent_roles: [role] });
    expect(sessionDelegationLabel(args)).toBe('Sub-agents: ' + role);
  });
});
