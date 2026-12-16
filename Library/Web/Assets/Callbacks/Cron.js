/**
 * Builds the crontab.guru address that explains a cron schedule: the blanks of the schedule become underscores.
 *
 * @param {string} schedule The cron schedule.
 * @returns {string} The address; the site's home when the schedule is empty.
 */
(function(schedule) {
    var base = "https://crontab.guru/";
    if (!schedule || !schedule.trim()) return base;
    return base + "#" + schedule.trim().replace(/\s+/g, "_");
})