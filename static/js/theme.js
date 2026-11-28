(function(){try{var t=localStorage.getItem("atlas-theme");if(t==="light"||t==="dark")document.documentElement.setAttribute("data-theme",t);}catch(e){}})();

(function(){try{if(!sessionStorage.getItem("atlas-intro")&&!matchMedia("(prefers-reduced-motion: reduce)").matches)document.documentElement.classList.add("intro-on");}catch(e){}})();
