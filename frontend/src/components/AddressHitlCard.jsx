import { useState } from 'react';

/**
 * Interactive Human-in-the-Loop (HITL) address confirmation card rendered inline in chat.
 *
 * Step 1: Asks whether the client's main address is correct (Yes / No).
 * Step 2 (on No): Shows all saved addresses connected to the user plus an "Other"
 * option to type a new address. If the user has no other saved addresses, the new
 * address input expands immediately without requiring an extra click.
 */
export function AddressHitlCard({ hitlRequest, disabled = false, onConfirmAddress }) {
  const mainAddress = hitlRequest?.main_address || '';
  const savedAddresses = Array.isArray(hitlRequest?.saved_addresses)
    ? hitlRequest.saved_addresses
    : [];

  const otherSavedAddresses = savedAddresses.filter(
    (addr) => !addr.is_main && addr.address_text !== mainAddress
  );

  const [step, setStep] = useState('confirm_main'); // 'confirm_main' | 'choose_address'
  const [showOtherInput, setShowOtherInput] = useState(false);
  const [newAddress, setNewAddress] = useState('');

  const handleConfirmMain = () => {
    if (disabled || !mainAddress) return;
    onConfirmAddress(mainAddress, false);
  };

  const handleRejectMain = () => {
    if (disabled) return;
    setStep('choose_address');
    // Immediately expand the new address input when no other saved addresses exist
    if (otherSavedAddresses.length === 0) {
      setShowOtherInput(true);
    }
  };

  const handleSelectSaved = (addressText) => {
    if (disabled || !addressText) return;
    onConfirmAddress(addressText, false);
  };

  const handleSubmitNewAddress = (e) => {
    e.preventDefault();
    const trimmed = newAddress.trim();
    if (disabled || !trimmed) return;
    onConfirmAddress(trimmed, true);
  };

  return (
    <div className="address-hitl-card" role="region" aria-label="Confirm project address">
      <div className="address-hitl-header">
        <span className="address-hitl-badge">📍 Address Confirmation</span>
      </div>

      {step === 'confirm_main' ? (
        <div className="address-hitl-body">
          <p className="address-hitl-question">
            Is <strong>{mainAddress}</strong> the correct address for this project?
          </p>
          <div className="address-hitl-actions">
            <button
              type="button"
              className="address-hitl-btn primary"
              onClick={handleConfirmMain}
              disabled={disabled}
            >
              ✓ Yes, use this address
            </button>
            <button
              type="button"
              className="address-hitl-btn secondary"
              onClick={handleRejectMain}
              disabled={disabled}
            >
              ✕ No, choose another
            </button>
          </div>
        </div>
      ) : (
        <div className="address-hitl-body">
          <p className="address-hitl-question">
            {otherSavedAddresses.length > 0
              ? 'Select a saved address or enter a new one:'
              : 'No other saved addresses found — enter the project address below:'}
          </p>

          {otherSavedAddresses.length > 0 && (
            <div className="address-hitl-list">
              {savedAddresses.map((addr) => (
                <button
                  key={`${addr.id}-${addr.address_text}`}
                  type="button"
                  className="address-hitl-option"
                  onClick={() => handleSelectSaved(addr.address_text)}
                  disabled={disabled}
                >
                  <span className="address-option-text">{addr.address_text}</span>
                  {addr.is_main && <span className="address-main-tag">Main</span>}
                </button>
              ))}
              {!showOtherInput && (
                <button
                  type="button"
                  className="address-hitl-option other"
                  onClick={() => setShowOtherInput(true)}
                  disabled={disabled}
                >
                  + Other (enter a new address)
                </button>
              )}
            </div>
          )}

          {showOtherInput && (
            <form onSubmit={handleSubmitNewAddress} className="address-hitl-new-form">
              <input
                type="text"
                className="address-hitl-input"
                placeholder="Enter full project address..."
                value={newAddress}
                onChange={(e) => setNewAddress(e.target.value)}
                disabled={disabled}
                autoFocus
              />
              <button
                type="submit"
                className="address-hitl-btn primary"
                disabled={disabled || !newAddress.trim()}
              >
                Use & Save Address
              </button>
            </form>
          )}

          <button
            type="button"
            className="address-hitl-back"
            onClick={() => {
              setStep('confirm_main');
              setShowOtherInput(false);
            }}
            disabled={disabled}
          >
            ← Back
          </button>
        </div>
      )}
    </div>
  );
}
