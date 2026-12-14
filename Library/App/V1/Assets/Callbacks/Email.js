/**
 * Opens the user's mail client on the draft written to the email store (EmailAPI), through a mailto: address.
 *
 * @param {object} email
 * @param {string|Array} [email.to]
 * @param {string|Array} [email.cc]
 * @param {string|Array} [email.bcc]
 * @param {string} [email.subject]
 * @param {string} [email.message]
 */
(function(email) {
    if (!email || Object.keys(email).length === 0) return window.dash_clientside.no_update;
    // Joins several addresses with the semicolon Outlook expects
    const formatAddresses = (addr) => Array.isArray(addr) ? addr.join(';') : (addr || '');
    let targetTo = formatAddresses(email.to);
    let targetCc = formatAddresses(email.cc);
    let targetBcc = formatAddresses(email.bcc);
    let targetSubject = email.subject || '';
    let targetMessage = email.message || '';
    const params = [];
    if (targetCc) params.push(`cc=${encodeURIComponent(targetCc)}`);
    if (targetBcc) params.push(`bcc=${encodeURIComponent(targetBcc)}`);
    if (targetSubject) params.push(`subject=${encodeURIComponent(targetSubject)}`);
    if (targetMessage) params.push(`body=${encodeURIComponent(targetMessage)}`);
    const queryString = params.length > 0 ? '?' + params.join('&') : '';
    window.location.href = `mailto:${targetTo}${queryString}`;
})