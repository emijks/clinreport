// Appended to the bundled OpenCRAVAT viewer's main.js, before webresult_run().
(() => {
  const stages = new Map([
    ['/result/service/getresulttablelevels', 'структура результата'],
    ['/result/service/variantcols', 'колонки вариантов'],
    ['/result/service/smartfilters', 'доступные фильтры'],
    ['/result/service/loadfiltersetting', 'сохранённый фильтр'],
    ['/result/service/loadlayoutsetting', 'сохранённый вид таблицы'],
    ['/result/service/status', 'сведения о результате'],
    ['/result/service/result', 'таблица результата'],
  ]);

  $.ajaxPrefilter((options, originalOptions, request) => {
    const stage = stages.get(options.url.split('?')[0]);
    if (!stage) return;

    request.fail((xhr, status) => {
      if (status === 'abort' || document.getElementById('clinreport-result-error')) return;
      removeLoadingDiv();
      const notice = document.createElement('div');
      notice.id = 'clinreport-result-error';
      notice.setAttribute('role', 'alert');
      notice.style.cssText = 'position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:10000;'
        + 'padding:16px;background:#fff;color:#222;border:2px solid #a13232;border-radius:6px;max-width:90vw;';
      const message = document.createElement('p');
      const reason = xhr.status >= 400 ? `HTTP ${xhr.status}`
        : status === 'parsererror' ? 'некорректный ответ сервера' : 'ошибка связи с сервером';
      message.textContent = `Не удалось загрузить результат OpenCRAVAT (${stage}, ${reason}).`;
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.textContent = 'Повторить загрузку';
      retry.addEventListener('click', () => window.location.reload());
      notice.append(message, retry);
      document.body.append(notice);
    });
  });
})();
