const services = document.querySelectorAll('.services button');
const result = document.querySelector('.shop-map p');

for (const service of services) {
  service.addEventListener('click', () => {
    for (const button of services) {
      button.setAttribute('aria-pressed', String(button === service));
    }
    result.textContent = service.dataset.result;
  });
}
